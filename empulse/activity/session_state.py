import asyncio
import logging
from datetime import datetime, timedelta, timezone

from empulse.config import settings

logger = logging.getLogger("empulse.state")


def _expected_end(session: dict, earlier: str = "") -> str:
    """When it ends without a pause, or "" if that cannot be told.

    The position Emby reports lags behind by up to the interval of the player's reports. The earlier
    answer stays while the difference is no larger, or the minute shown would jump back and forth."""
    if session.get("is_paused") or not session.get("runtime_ticks"):
        return ""
    left = timedelta(microseconds=max(0, session["runtime_ticks"] - session.get("progress_ticks", 0)) // 10)
    end = datetime.fromisoformat(session["updated_at"]) + left
    if earlier and abs(end - datetime.fromisoformat(earlier)) < timedelta(seconds=30):
        return earlier
    return end.isoformat()


def set_history_id(
    session: dict, history_id: int, base_duration: int = 0, base_paused: int = 0, base_pause_events: list | None = None,
) -> None:
    """Associate a DB history row with this session.

    base_duration/base_paused: accumulated values from a prior merged record,
    so updates can add the current session's values on top.
    base_pause_events: pause events from the prior record to preserve across merges.
    """
    session["history_id"] = history_id
    session["base_duration"] = base_duration
    session["base_paused"] = base_paused
    if base_pause_events:
        # Prepend prior events so they're not lost on merge
        session["pause_events"] = base_pause_events + session.get("pause_events", [])


def history_ids(sessions: list[dict]) -> set[int]:
    """The rows in the history of these plays. One that has just begun can have none yet."""
    return {s["history_id"] for s in sessions if s.get("history_id")}


class SessionStateTracker:
    """In-memory tracker for active playback sessions."""

    def __init__(self):
        self._sessions: dict[str, dict] = {}
        # Removed sessions whose end is not in the history yet, oldest first
        self.ended: list[dict] = []
        # Held while sessions are matched with history rows and written to them
        self.lock = asyncio.Lock()

    @staticmethod
    def _gap_limit() -> float:
        """Longest time in seconds between two sightings that still counts as unbroken."""
        return max(30, 3 * settings.poll_interval)

    def _active_since_last_sighting(self, existing: dict, data: dict, now: str) -> float:
        """Seconds of playback between the previous sighting and this one.

        Over a short gap the clock is reliable, while the position also moves on
        seeks and late resume reports. Over a long one (Emby unreachable) the clock
        proves nothing, so only time the position backs up is counted.
        """
        if existing.get("is_paused"):
            return 0.0
        last_seen = datetime.fromisoformat(existing["updated_at"])
        gap = (datetime.fromisoformat(now) - last_seen).total_seconds()
        if gap > self._gap_limit():
            advanced = (data.get("progress_ticks", 0) - existing.get("progress_ticks", 0)) / 10_000_000
            gap = min(gap, advanced)
        return max(0.0, gap)

    def update_session(self, session_key: str, data: dict) -> str:
        """Update or create a session. Returns the transition: 'new', 'updated', 'paused', 'resumed', or 'unchanged'."""
        now = datetime.now(timezone.utc).isoformat()

        if session_key not in self._sessions:
            data["started_at"] = now
            data["updated_at"] = now
            data["ends_at"] = _expected_end(data)
            data["paused_seconds"] = 0
            data["active_seconds"] = 0.0
            data["start_progress_ticks"] = data.get("progress_ticks", 0)
            data["pause_events"] = []
            data["history_id"] = None
            data["last_db_write"] = None
            # If the session is already paused when first seen, start tracking the pause
            if data.get("is_paused"):
                data["pause_start"] = now
                data["pause_start_ticks"] = data.get("progress_ticks", 0)
            else:
                data["pause_start"] = None
                data["pause_start_ticks"] = None
            self._sessions[session_key] = data
            logger.info(f"New session: {session_key} - {data.get('user_name')} playing {data.get('item_name')}")
            return "new"

        existing = self._sessions[session_key]
        was_paused = existing.get("is_paused", False)
        is_paused = data.get("is_paused", False)

        # Carry over pause events list
        data["pause_events"] = list(existing.get("pause_events", []))

        # Track pause duration
        if is_paused and not was_paused:
            data["pause_start"] = now
            data["pause_start_ticks"] = data.get("progress_ticks", 0)
            data["paused_seconds"] = existing.get("paused_seconds", 0)
            transition = "paused"
        elif not is_paused and was_paused and existing.get("pause_start"):
            pause_start = datetime.fromisoformat(existing["pause_start"])
            pause_dur = (datetime.now(timezone.utc) - pause_start).total_seconds()
            data["paused_seconds"] = existing.get("paused_seconds", 0) + int(pause_dur)
            data["pause_start"] = None
            data["pause_start_ticks"] = None
            # Record the completed pause event
            data["pause_events"].append({
                "start": existing["pause_start"],
                "end": now,
                "duration_s": int(pause_dur),
                "position_ticks": existing.get("pause_start_ticks", 0),
            })
            transition = "resumed"
        else:
            data["paused_seconds"] = existing.get("paused_seconds", 0)
            data["pause_start"] = existing.get("pause_start")
            data["pause_start_ticks"] = existing.get("pause_start_ticks")
            transition = "updated"

        # Float on purpose: truncating on every poll would lose time
        data["active_seconds"] = (
            existing.get("active_seconds", 0.0) + self._active_since_last_sighting(existing, data, now)
        )
        data["started_at"] = existing["started_at"]
        data["start_progress_ticks"] = existing.get("start_progress_ticks", 0)
        data["updated_at"] = now
        data["ends_at"] = _expected_end(data, existing.get("ends_at", ""))
        data["history_id"] = existing.get("history_id")
        data["base_duration"] = existing.get("base_duration", 0)
        data["base_paused"] = existing.get("base_paused", 0)
        data["last_db_write"] = existing.get("last_db_write")
        self._sessions[session_key] = data
        return transition

    def remove_session(self, session_key: str) -> dict | None:
        """Remove and return a session (playback stopped)."""
        session = self._sessions.pop(session_key, None)
        if session:
            ended = datetime.now(timezone.utc)
            last_seen = datetime.fromisoformat(session["updated_at"])
            tail = (ended - last_seen).total_seconds()
            if tail > self._gap_limit():
                # Emby was unreachable; nothing shows that playback went on
                ended = last_seen
            elif not session.get("is_paused"):
                session["active_seconds"] = session.get("active_seconds", 0.0) + max(0.0, tail)
            session["updated_at"] = ended.isoformat()
            # Finalize any ongoing pause
            if session.get("pause_start"):
                pause_start = datetime.fromisoformat(session["pause_start"])
                pause_dur = (ended - pause_start).total_seconds()
                session["paused_seconds"] = session.get("paused_seconds", 0) + int(pause_dur)
                # Record the final pause event
                events = session.get("pause_events", [])
                events.append({
                    "start": session["pause_start"],
                    "end": ended.isoformat(),
                    "duration_s": int(pause_dur),
                    "position_ticks": session.get("pause_start_ticks", 0),
                })
                session["pause_events"] = events
            logger.info(f"Session ended: {session_key} - {session.get('user_name')}")
        return session

    def end_session(self, session_key: str) -> None:
        """Playback stopped. The session stays in *ended* until its end is in the history."""
        if session := self.remove_session(session_key):
            self.ended.append(session)

    def get_all_sessions(self) -> list[dict]:
        return list(self._sessions.values())

    def get_unsaved_sessions(self) -> list[dict]:
        """Whose play time will still be written: the active ones, and ended ones the database did not take yet."""
        return [*self._sessions.values(), *self.ended]

    def get_session(self, session_key: str) -> dict | None:
        return self._sessions.get(session_key)

    def get_active_keys(self) -> set[str]:
        return set(self._sessions.keys())

    def clear(self):
        self._sessions.clear()
        self.ended.clear()


class AllSessions:
    """One view for the dashboard and safe writes, with independent state for each poller."""

    def __init__(self, trackers: list[SessionStateTracker]):
        self.trackers = trackers
        self.lock = asyncio.Lock()
        for tracker in trackers:
            tracker.lock = self.lock

    def get_all_sessions(self) -> list[dict]:
        return [session for tracker in self.trackers for session in tracker.get_all_sessions()]

    def get_unsaved_sessions(self) -> list[dict]:
        return [session for tracker in self.trackers for session in tracker.get_unsaved_sessions()]
