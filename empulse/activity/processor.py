import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Callable

from empulse.activity.session_state import SessionStateTracker, set_history_id
from empulse.emby.models import EmbySessionInfo
from empulse.db import history as history_db, users as users_db
from empulse.finished import WATCHED_PERCENT
from empulse.stream_kind import stream_kind

logger = logging.getLogger("empulse.processor")

# Live TV has no fixed runtime, so progress/watched stats are meaningless and
# the "watched" duration balloons to absurd values. Emby types these items as
# TvChannel; ignore them entirely so they never reach history.
LIVE_TV_ITEM_TYPES = {"TvChannel", "LiveTvChannel", "Program", "Recording"}

MAX_RUNTIMES = 1.5  # longest play time of one play


def _transcoding(data: dict) -> dict:
    return {column: data[column] for column in history_db.TRANSCODING_COLUMNS}


def _use_last_transcoding(session: dict) -> None:
    """Unless Emby calls the stream "DirectPlay", or it plays another audio track than the details are about."""
    last = session["last_transcoding"]
    if not last or session["play_method"] not in ("Transcode", "DirectStream"):
        return
    now, then = (json.loads(d["stream_info"] or "{}") for d in (session, last))
    if not now.get("audio") or not then.get("audio") or now["audio"] == then["audio"]:
        session.update(last)
        if now.get("video") or now.get("audio"):
            # The selected subtitles can change without new details. They are known from every sighting with streams.
            then.pop("subtitle", None)
            if "subtitle" in now:
                then["subtitle"] = now["subtitle"]
            session["stream_info"] = json.dumps(then)


def _time_between(earlier: str, later: str) -> timedelta:
    return datetime.fromisoformat(later) - datetime.fromisoformat(earlier)


def _is_other_conversion(method: str | None, earlier: str | None) -> bool:
    return {method, earlier} == {"Transcode", "DirectStream"}


class ActivityProcessor:
    def __init__(self, state_tracker: SessionStateTracker, db_factory: Callable):
        self.state = state_tracker
        self.get_db = db_factory
        self._pending_updates: list[str] = []

    def _build_stream_info(self, s: EmbySessionInfo) -> str:
        """Build a JSON string with source and transcode stream details."""
        item = s.now_playing_item
        tc = s.transcoding_info
        info = {}

        if item:
            # The audio track that is played first, so that it is the one that counts
            played = s.play_state.audio_stream_index if s.play_state else None
            for ms in sorted(item.media_streams, key=lambda ms: played is None or ms.index != played):
                if ms.type == "Video" and "video" not in info:
                    framerate = ms.real_frame_rate or ms.average_frame_rate
                    info["video"] = {
                        "codec": (ms.codec or "").upper(),
                        "profile": ms.profile,
                        "bitrate": ms.bit_rate,
                        "width": ms.width,
                        "height": ms.height,
                        "framerate": round(framerate, 1) if framerate else None,
                        "bit_depth": ms.bit_depth,
                        "video_range": ms.video_range or "SDR",
                        "aspect_ratio": ms.aspect_ratio,
                    }
                elif ms.type == "Audio" and "audio" not in info:
                    info["audio"] = {
                        "codec": (ms.codec or "").upper(),
                        "bitrate": ms.bit_rate,
                        "channels": ms.channels,
                        "sample_rate": ms.sample_rate,
                        "language": ms.language,
                    }

            selected = s.play_state.subtitle_stream_index if s.play_state else None
            for ms in item.media_streams:
                if ms.type == "Subtitle" and selected is not None and ms.index == selected:
                    info["subtitle"] = {"codec": (ms.codec or "").upper() or None, "is_external": ms.is_external}

            # Media container
            if item.container:
                total_bitrate = None
                vid = info.get("video", {})
                aud = info.get("audio", {})
                if vid.get("bitrate") or aud.get("bitrate"):
                    total_bitrate = (vid.get("bitrate") or 0) + (aud.get("bitrate") or 0)
                info["media"] = {
                    "container": (item.container or "").upper(),
                    "bitrate": total_bitrate,
                    "resolution": f"{vid.get('height', '')}p" if vid.get("height") else None,
                }

        # Transcode output details
        if tc:
            info["transcode"] = {
                "video_codec": (tc.video_codec or "").upper() if tc.video_codec else None,
                "audio_codec": (tc.audio_codec or "").upper() if tc.audio_codec else None,
                "container": (tc.container or "").upper() if tc.container else None,
                "bitrate": tc.bitrate,
                "video_bitrate": tc.video_bitrate,
                "audio_bitrate": tc.audio_bitrate,
                "width": tc.width,
                "height": tc.height,
                # ponytail: Emby's TranscodingInfo.Framerate is unreliable and
                # sometimes reports absurd values (e.g. 5792 fps). Drop anything
                # implausible so the UI falls back to the source framerate.
                "framerate": tc.framerate if tc.framerate and tc.framerate <= 240 else None,
                "audio_channels": tc.audio_channels,
                "is_video_direct": tc.is_video_direct,
                "is_audio_direct": tc.is_audio_direct,
                "reasons": tc.transcode_reasons,
                # Emby also says False if the picture is not converted or it does not know yet. Then the name is missing.
                "is_decoder_hardware": tc.video_decoder_is_hardware if tc.video_decoder else None,
                "is_encoder_hardware": tc.video_encoder_is_hardware if tc.video_encoder else None,
            }
            # ponytail: only log the mystery case — transcoding but Emby gave no
            # reason. Direct-play sessions and reason-tagged ones don't need noise.
            if not tc.transcode_reasons:
                logger.info(
                    "Transcode without reasons for %s: video_direct=%s audio_direct=%s "
                    "container=%s->%s vcodec->%s acodec->%s",
                    item.name if item else "?",
                    tc.is_video_direct,
                    tc.is_audio_direct,
                    (item.container or "").upper() if item else None,
                    (tc.container or "").upper() if tc.container else None,
                    (tc.video_codec or "").upper() if tc.video_codec else None,
                    (tc.audio_codec or "").upper() if tc.audio_codec else None,
                )

        return json.dumps(info) if info else "{}"

    def _build_session_data(self, s: EmbySessionInfo) -> dict:
        item = s.now_playing_item
        ps = s.play_state
        tc = s.transcoding_info

        # Use Emby's own play method and per-stream direct flags as-is.
        play_method = ps.play_method if ps else None

        video_decision = "Direct Play"
        audio_decision = "Direct Play"
        if tc:
            if tc.is_video_direct is True:
                video_decision = "Direct Stream"
            elif tc.is_video_direct is False:
                video_decision = "Transcode"
            if tc.is_audio_direct is True:
                audio_decision = "Direct Stream"
            elif tc.is_audio_direct is False:
                audio_decision = "Transcode"

        return {
            "session_key": f"{s.user_id}_{s.device_id}_{item.id}" if item else s.id,
            "emby_session_id": s.id,
            "server_id": s.server_number,
            "user_id": s.user_id,
            "user_name": s.user_name,
            "client": s.client,
            "device_name": s.device_name,
            "ip_address": s.remote_end_point,
            "item_id": item.id if item else None,
            "item_name": item.name if item else None,
            "item_type": item.type if item else None,
            "series_name": item.series_name if item else None,
            "series_id": item.series_id if item else None,
            "season_number": item.parent_index_number if item else None,
            "episode_number": item.index_number if item else None,
            "year": item.production_year if item else None,
            "runtime_ticks": item.run_time_ticks or 0 if item else 0,
            "progress_ticks": ps.position_ticks or 0 if ps else 0,
            "is_paused": ps.is_paused if ps else False,
            "play_method": play_method,
            "transcode_video_codec": tc.video_codec if tc else None,
            "transcode_audio_codec": tc.audio_codec if tc else None,
            "video_decision": video_decision,
            "audio_decision": audio_decision,
            "stream_info": self._build_stream_info(s),
            "state": "paused" if (ps and ps.is_paused) else "playing",
        }

    async def process_sessions(self, emby_sessions: list[EmbySessionInfo]):
        """Process a fresh list of sessions from Emby. Detect new, updated, and stopped sessions."""
        async with self.state.lock:
            await self._process_sessions(emby_sessions)

    async def save_missing(self):
        """Try again to save the starts and stops the database did not take, while Emby cannot say what is playing."""
        async with self.state.lock:
            is_writable = await self._save_ended()
            for session in self.state.get_all_sessions():
                if is_writable and not session["history_id"]:
                    is_writable = await self._save_start(session)

    async def _process_sessions(self, emby_sessions: list[EmbySessionInfo]):
        # Filter to only sessions that are actually playing something
        active = {
            f"{s.user_id}_{s.device_id}_{s.now_playing_item.id}": s
            for s in emby_sessions
            if s.now_playing_item and s.user_id
            and s.now_playing_item.type not in LIVE_TV_ITEM_TYPES
        }

        current_keys = self.state.get_active_keys()
        new_keys = set(active.keys())

        for key in current_keys - new_keys:
            self.state.end_session(key)
        # An ended play has to be in the history first, because a new one can continue it
        is_writable = await self._save_ended()

        # New or updated sessions
        for key, emby_session in active.items():
            data = self._build_session_data(emby_session)
            earlier = self.state.get_session(key)
            self._settle_transcoding(data, earlier, is_reported=emby_session.transcoding_info is not None)
            is_corrected = bool(earlier) and (
                earlier["play_method"] != data["play_method"] or stream_kind(earlier) != stream_kind(data)
            )
            transition = self.state.update_session(key, data)
            if is_writable and not data["history_id"]:
                is_writable = await self._save_start(data)

            # Queue in-progress history updates. State changes and another stream kind flush immediately,
            # and so does a play that goes on, whose kind can be another one than before.
            self._queue_history_update(key, force=is_corrected or transition in ("paused", "resumed"))

        # Flush all queued updates in a single transaction. An ended play goes first, or it would
        # replace what another device has written to the same record since.
        if is_writable:
            await self._flush_history_updates()

    @staticmethod
    def _settle_transcoding(data: dict, earlier: dict | None, *, is_reported: bool) -> None:
        """Fill in what Emby leaves out of a sighting.

        It calls a transcode "DirectPlay" until the player first reports its progress, and sends the
        details of the transcode only now and then. Those of a direct stream stop after a few seconds."""
        earlier = earlier or {}
        data["play_method"] = data["play_method"] or earlier.get("play_method")
        if is_reported:
            data["last_transcoding"] = _transcoding(data)
        elif _is_other_conversion(data["play_method"], earlier.get("play_method")):
            data["last_transcoding"] = None
        else:
            data["last_transcoding"] = earlier.get("last_transcoding")
        _use_last_transcoding(data)

    @staticmethod
    def _take_over_transcoding(session: dict, record: dict) -> None:
        """When a play goes on and Emby has not sent the details of its transcode again yet."""
        if (
            session["last_transcoding"] or '"transcode"' not in (record["stream_info"] or "")
            or _is_other_conversion(session["play_method"], record["play_method"])
        ):
            return
        session["last_transcoding"] = _transcoding(record)
        _use_last_transcoding(session)

    def _calc_progress(self, session: dict) -> dict:
        """Calculate duration/progress stats from a session dict.

        Accounts for base_duration/base_paused from merged records so the DB
        total accumulates correctly across resumed sessions.
        """
        paused_seconds = session.get("paused_seconds", 0)
        session_duration = int(session.get("active_seconds", 0))

        runtime_seconds = session.get("runtime_ticks", 0) // 10_000_000

        # Add base values from a prior merged record
        base_duration = session.get("base_duration", 0)
        base_paused = session.get("base_paused", 0)
        total_duration = base_duration + session_duration
        total_paused = base_paused + paused_seconds

        # ponytail: cap the ACCUMULATED total at ~1.5x the item's runtime. Each
        # resume merges into the same record (base_duration = prior total), so
        # capping only the per-session portion let a repeatedly re-merged session
        # grow unbounded (seen: 470x runtime). 1.5x leaves room for rewinds and
        # re-watched segments; a genuine re-watch opens a NEW record via rewatch
        # detection in _start_history, so it isn't clipped here.
        if runtime_seconds > 0:
            total_duration = min(total_duration, int(runtime_seconds * MAX_RUNTIMES))

        runtime = session.get("runtime_ticks", 0)
        progress = session.get("progress_ticks", 0)
        percent = round(progress / runtime * 100, 1) if runtime else 0
        watched = percent >= WATCHED_PERCENT

        return {
            # Last sighting, or the end of playback once the session was removed
            "stopped_at": session["updated_at"],
            "duration_seconds": total_duration,
            "paused_seconds": total_paused,
            "pause_events": json.dumps(session.get("pause_events", [])),
            "percent_complete": percent,
            "watched": 1 if watched else 0,
            "progress_ticks": progress,
            "item_type": session.get("item_type"),
            **{column: session.get(column) for column in history_db.STREAM_COLUMNS},
            "_session_duration": session_duration,  # just this session's portion
        }

    @staticmethod
    def _history_record(session: dict, stats: dict) -> dict:
        """A new row of the history, with the progress from _calc_progress."""
        return {
            "session_key": session.get("session_key", ""),
            "server_id": session.get("server_id"),
            "user_id": session.get("user_id"),
            "user_name": session.get("user_name"),
            "client": session.get("client"),
            "device_name": session.get("device_name"),
            "ip_address": session.get("ip_address"),
            "item_id": session.get("item_id"),
            "item_name": session.get("item_name"),
            "item_type": session.get("item_type"),
            "series_name": session.get("series_name"),
            "series_id": session.get("series_id"),
            "season_number": session.get("season_number"),
            "episode_number": session.get("episode_number"),
            "year": session.get("year"),
            "runtime_ticks": session.get("runtime_ticks", 0),
            "progress_ticks": stats["progress_ticks"],
            **{column: stats[column] for column in history_db.STREAM_COLUMNS},
            "started_at": session.get("started_at"),
            "stopped_at": stats["stopped_at"],
            "duration_seconds": stats["duration_seconds"],
            "paused_seconds": stats["paused_seconds"],
            "percent_complete": stats["percent_complete"],
            "watched": stats["watched"],
        }

    async def _save_start(self, session: dict) -> bool:
        """Start the history of a play, or leave it for the next poll. Returns whether the database takes writes."""
        try:
            await self._start_history(session)
        except sqlite3.OperationalError as e:
            logger.warning(f"Could not save the start of a play, trying again with the next poll: {e}")
            return False
        except Exception as e:
            logger.error(f"Could not save the start of the play {session.get('session_key')}: {e}")
        return True

    async def _start_history(self, session: dict):
        """Create a history record when playback starts (or merge into a recent one)."""
        db = self.get_db()
        user_id = session.get("user_id")
        item_id = session.get("item_id")
        stats = self._calc_progress(session)

        # Check if we should merge into a recent record for same user+item
        existing = None
        if user_id and item_id:
            existing = await history_db.find_recent_history(db, user_id, item_id)

        if existing:
            # Detect re-watch: new session starts near beginning, old one was further in
            start_ticks = session.get("start_progress_ticks", 0)
            prev_ticks = existing.get("progress_ticks", 0)
            runtime = session.get("runtime_ticks", 0)
            rewatch_threshold = runtime * 0.05 if runtime > 0 else 0

            if start_ticks < rewatch_threshold and prev_ticks > rewatch_threshold:
                logger.info(
                    f"Re-watch detected (new entry): {session.get('user_name')} - "
                    f"{session.get('item_name')}"
                )
                existing = None

        # Otherwise the credits on the next evening would move a play to that evening, although it was over before
        if existing and existing["watched"] and _time_between(existing["stopped_at"], session["started_at"]) >= history_db.LONG_BREAK:
            existing = None

        if existing:
            history_id = existing["id"]
            self._take_over_transcoding(session, existing)
            base_duration = existing.get("duration_seconds", 0)
            base_paused = existing.get("paused_seconds", 0)
            # Load existing pause events so they're not lost on merge
            base_pause_events = []
            try:
                raw = existing.get("pause_events", "[]")
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, list):
                    base_pause_events = parsed
            except (ValueError, TypeError):
                pass
            # Store base values so future updates accumulate correctly.
            # Don't update DB here — what follows a start does it with correct totals.
            set_history_id(session, history_id, base_duration, base_paused, base_pause_events)
            logger.info(
                f"History resumed (id={history_id}): {session.get('user_name')} - "
                f"{session.get('item_name')}"
            )
            return
        else:
            record = self._history_record(session, stats)
            history_id = await history_db.insert_history_returning_id(db, record)
            logger.info(
                f"History started (id={history_id}): {session.get('user_name')} - "
                f"{session.get('item_name')}"
            )

        set_history_id(session, history_id)
        # Mark the initial write so throttling starts from here
        session["last_db_write"] = datetime.now(timezone.utc).isoformat()

    # How often (seconds) to write routine progress updates per session.
    # State changes (pause/resume/stop) and a corrected play method or stream kind always write immediately.
    DB_WRITE_INTERVAL = 30

    def _queue_history_update(self, session_key: str, force: bool = False):
        """Add a session to the pending-update queue if enough time has elapsed."""
        session = self.state._sessions.get(session_key)
        if not session or not session.get("history_id"):
            return

        if not force:
            last_write = session.get("last_db_write")
            if last_write:
                try:
                    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(last_write)).total_seconds()
                    if elapsed < self.DB_WRITE_INTERVAL:
                        return
                except (ValueError, TypeError):
                    pass

        if session_key not in self._pending_updates:
            self._pending_updates.append(session_key)

    async def _flush_history_updates(self):
        """Batch-write all queued history updates in a single transaction."""
        pending = getattr(self, "_pending_updates", [])
        if not pending:
            return
        self._pending_updates = []

        db = self.get_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            for session_key in pending:
                session = self.state._sessions.get(session_key)
                if not session:
                    continue
                history_id = session.get("history_id")
                if not history_id:
                    continue
                stats = self._calc_progress(session)
                await history_db.write_progress(db, history_id, stats)
                session["last_db_write"] = now_iso
            await db.commit()
        except Exception as e:
            logger.error(f"Failed to flush {len(pending)} history updates: {e}")

    async def _save_ended(self) -> bool:
        """Finalize the plays that ended. Those that do not fit in now stay for the next poll.

        Returns whether the database took everything."""
        while self.state.ended:
            session = self.state.ended[0]
            try:
                await self._finalize_history(session)
            except sqlite3.OperationalError as e:
                # The others would fail as well, each after waiting for the lock
                logger.warning(f"Could not save {len(self.state.ended)} ended plays, trying again with the next poll: {e}")
                return False
            except Exception:
                logger.exception(f"Could not save the ended play {session.get('session_key')}")
            self.state.ended.pop(0)
        return True

    async def _finalize_history(self, session: dict):
        """Finalize a history record when playback stops and update user stats.

        Can be repeated if the database was locked: the user stats come last, so they count a play once."""
        db = self.get_db()
        if not session["history_id"]:
            await self._start_history(session)
        history_id = session["history_id"]
        stats = self._calc_progress(session)
        await history_db.update_active_history(db, history_id, stats)

        if session.get("user_id"):
            # Only this session's duration, not the merged total
            await users_db.update_user_stats(db, session["user_id"], stats["_session_duration"], stats["stopped_at"])

        logger.info(
            f"History finalized (id={history_id}): {session.get('user_name')} - "
            f"{session.get('item_name')} ({stats['duration_seconds']}s, {stats['percent_complete']}%)"
        )
