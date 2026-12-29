"""Take over the plays that the Emby plugin Playback Reporting recorded before Empulse.

The plugin starts a new row at every stop and change of the playback method. Rows are
matched into plays here, and play_origins remembers which row became part of which play.
See GLOSSARY.md for imported play and import boundary.
"""

import asyncio
import json
import logging
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from empulse.activity.processor import LIVE_TV_ITEM_TYPES, MAX_RUNTIMES, WATCHED_PERCENT
from empulse.backups import run_io
from empulse.database import MIN_PLAY_SECONDS
from empulse.db.history import FIRST_YEAR, OWN_PLAY, SAME_PLAY, insert_sql
from empulse.emby.cache import remember_for
from empulse.emby.client import EmbyClient, IncompleteAnswerError, PlaybackReportingError, describe_problem
from empulse.emby.models import EmbyNowPlayingItem, PlaybackReportingRow
from empulse.i18n import mark, message_of, t
from empulse.safe_write import UnsavedSessions, ChangeError, SafeWriter
from empulse.stream_kind import cost, stream_kind

logger = logging.getLogger("empulse.playback_import")

_TICKS = 10_000_000
# The plugin updates a running row every 20 seconds, after errors only every 5 minutes.
_STILL_RUNNING = timedelta(minutes=10)
_RECENT_SECONDS = 300

_EPISODE = re.compile(r"(?P<series>.*?) - s(?P<season>\d*)e(?P<episode>\d*) - (?P<title>.*)", re.DOTALL)
_METHOD = re.compile(r"(?P<method>\w+)(?: \(v:(?P<video>\S*) a:(?P<audio>\S*)\))?")


@dataclass(frozen=True)
class _Part:
    """One usable row of the plugin."""

    origin: str
    start: datetime
    end: datetime
    played: int
    paused: int
    row: PlaybackReportingRow


@dataclass
class ImportablePlay:
    item: EmbyNowPlayingItem | None  # what Emby has, if it still is what was played
    user_name: str | None = None
    parts: list[_Part] = field(default_factory=list)

    @property
    def user_id(self) -> str:
        return self.parts[0].row.user_id

    @property
    def runtime_ticks(self) -> int:
        return (self.item and self.item.run_time_ticks) or 0

    @property
    def started_at(self) -> datetime:
        return self.parts[0].start

    @property
    def stopped_at(self) -> datetime:
        return max(p.end for p in self.parts)

    @property
    def duration_seconds(self) -> int:
        played = sum(p.played for p in self.parts)
        return min(played, int(self.runtime_ticks / _TICKS * MAX_RUNTIMES)) if self.runtime_ticks else played

    @property
    def percent(self) -> float | None:
        if not self.runtime_ticks:
            return None
        return min(100, round(self.duration_seconds * _TICKS / self.runtime_ticks * 100, 1))

    def continues_with(self, part: _Part) -> bool:
        return part.start - self.stopped_at < SAME_PLAY and (self.percent or 0) < WATCHED_PERCENT

    def record(self) -> dict:
        """The play as a row of the history."""
        longest = max(self.parts, key=lambda p: p.played).row
        percent = self.percent
        item_type = (self.item and self.item.type) or longest.item_type
        # The longest part among those of the most expensive kind
        by_length = sorted(self.parts, key=lambda p: p.played, reverse=True)
        stream = max((_stream(p.row) for p in by_length), key=lambda s: cost(stream_kind({**s, "item_type": item_type})))
        return {
            "session_key": "playback-reporting",
            "server_id": longest.server_number,
            "user_id": self.user_id,
            "user_name": self.user_name,
            "client": longest.client_name,
            "device_name": longest.device_name,
            "ip_address": longest.remote_address,
            "item_id": longest.item_id,
            "item_type": item_type,
            **_names(self.item, self.parts[0].row),
            "runtime_ticks": self.runtime_ticks,
            "progress_ticks": min(self.duration_seconds * _TICKS, self.runtime_ticks),
            **stream,
            "started_at": self.started_at.isoformat(),
            "stopped_at": self.stopped_at.isoformat(),
            "duration_seconds": self.duration_seconds,
            "paused_seconds": sum(p.paused for p in self.parts),
            "percent_complete": percent,
            "watched": int(percent is not None and percent >= WATCHED_PERCENT),
        }


@dataclass(frozen=True)
class UserTotal:
    user_name: str
    plays: int
    seconds: int
    first: str
    last: str


@dataclass(frozen=True)
class ImportCheck:
    plays: list[ImportablePlay]
    live_tv_plays: int  # left out
    removed_user_plays: int  # left out
    unusable: int  # rows without a user, item, possible time or play time

    @property
    def seconds(self) -> int:
        return sum(p.duration_seconds for p in self.plays)

    @property
    def too_short(self) -> int:
        return sum(p.duration_seconds < MIN_PLAY_SECONDS for p in self.plays)

    @property
    def users(self) -> list[UserTotal]:
        """Most plays first."""
        by_user = defaultdict(list)
        for play in self.plays:
            by_user[play.user_id].append(play)
        totals = [
            UserTotal(
                plays[0].user_name or t("Unknown"), len(plays), sum(p.duration_seconds for p in plays),
                min(p.started_at for p in plays).isoformat(), max(p.started_at for p in plays).isoformat(),
            )
            for plays in by_user.values()
        ]
        return sorted(totals, key=lambda total: (-total.plays, total.user_name.casefold()))


@dataclass(frozen=True)
class ImportEntry:
    created_at: str
    play_count: int
    first: str
    last: str


@dataclass(frozen=True)
class _Source:
    """Everything Emby knows, read before the change starts."""

    loaded_at: datetime
    rows: list[PlaybackReportingRow]
    user_names: dict[str, str]
    playing: set[tuple[str, str]]  # user and item
    items: dict[str, EmbyNowPlayingItem]


def _split_name(name: str) -> tuple[str, int | None, int | None, str] | None:
    """Series, season, episode and title from the name the plugin gives an episode."""
    match = _EPISODE.fullmatch(name)
    if not match:
        return None
    number = {k: int(match[k]) if match[k] else None for k in ("season", "episode")}
    return match["series"], number["season"], number["episode"], match["title"]


def _normal(text: str | None) -> str:
    return (text or "").strip().casefold()


def _fits(item: EmbyNowPlayingItem, row: PlaybackReportingRow) -> bool:
    """Whether an ID still means what was played. A rebuilt library gives it to something else."""
    name = _normal(row.item_name)
    if item.type == "Episode":
        played = _split_name(row.item_name or "")
        if not played:
            return False
        series, season, episode, title = played
        # One of them can change: series are renamed, and new episodes get their title later.
        # Without numbers, both of the others have to match.
        return sum((
            _normal(series) == _normal(item.series_name),
            None not in (season, episode)
            and (season, episode) == (item.parent_index_number, item.index_number),
            _normal(title) == _normal(item.name),
        )) >= 2
    if item.type == "Audio":  # Artist - Song (Album)
        return f" - {_normal(item.name)} (" in name
    return name == _normal(item.name) != ""


def _names(item: EmbyNowPlayingItem | None, row: PlaybackReportingRow) -> dict:
    if item:
        return {
            "item_name": item.name, "series_name": item.series_name, "series_id": item.series_id,
            "season_number": item.parent_index_number, "episode_number": item.index_number,
            "year": item.production_year,
        }
    episode = _split_name(row.item_name or "") if row.item_type == "Episode" else None
    series, season, number, title = episode or (None, None, None, row.item_name)
    return {"item_name": title, "series_name": series, "season_number": season, "episode_number": number}


def _stream(row: PlaybackReportingRow) -> dict:
    """What a method such as "Transcode (v:h264 a:direct)" says, in the columns of the history."""
    match = _METHOD.fullmatch(row.playback_method or "")
    if not match or match["method"] == "na":
        return {}
    method = match["method"]
    if method != "Transcode":
        return {"play_method": method}
    stream: dict = {"play_method": method}
    transcode: dict = {"reasons": (row.transcode_reasons or "").split()}
    for kind in ("video", "audio"):
        codec = match[kind]
        if codec:
            direct = codec == "direct"
            stream[f"{kind}_decision"] = "Direct Stream" if direct else "Transcode"
            stream[f"transcode_{kind}_codec"] = None if direct else codec
            transcode[f"is_{kind}_direct"] = direct
            transcode[f"{kind}_codec"] = None if direct else codec.upper()
    return stream | {"stream_info": json.dumps({"transcode": transcode})}


def _part(row: PlaybackReportingRow) -> _Part | None:
    """None if the row is broken."""
    if not row.user_id or not row.item_id or not row.started_at or row.play_duration is None:
        return None
    try:
        start = datetime.fromisoformat(row.started_at).replace(tzinfo=timezone.utc)
        total, paused = int(row.play_duration), int(row.pause_duration or 0)
        end = start + timedelta(seconds=total)
    except (ValueError, OverflowError):
        return None
    if total < 0 or start.year < FIRST_YEAR:
        return None
    paused = min(max(0, paused), total)
    # The row ID changes when the database is compacted. The time has fractions of a second.
    origin = f"{row.date_created}|{row.user_id}|{row.item_id}"
    return _Part(origin, start, end, total - paused, paused, row)


def _boundary(db: sqlite3.Connection, now: datetime) -> datetime:
    """The import boundary: the start of the earliest play that Empulse recorded itself, or now."""
    [first] = db.execute(
        f"""SELECT MIN(started_at) FROM (
               SELECT started_at FROM history WHERE {OWN_PLAY}
               UNION ALL SELECT started_at FROM deleted_own_plays_start)"""
    ).fetchone()
    if first is None:
        return now
    start = datetime.fromisoformat(first)
    return start if start.tzinfo else start.replace(tzinfo=timezone.utc)


def _join(parts: Iterable[_Part], source: _Source) -> list[ImportablePlay]:
    plays: list[ImportablePlay] = []
    latest: dict[tuple[str, str], ImportablePlay] = {}
    for part in sorted(parts, key=lambda p: p.start):
        key = part.row.user_id, part.row.item_id
        play = latest.get(key)
        if not play or not play.continues_with(part):
            item = source.items.get(part.row.item_id)
            play = latest[key] = ImportablePlay(
                item if item and _fits(item, part.row) else None, source.user_names.get(part.row.user_id))
            plays.append(play)
        play.parts.append(part)
    return plays


def _find(db: sqlite3.Connection, source: _Source) -> ImportCheck:
    boundary = _boundary(db, source.loaded_at)
    known = {r[0] for r in db.execute("SELECT origin FROM play_origins")}
    parts: dict[str, _Part] = {}
    unusable = 0
    limit = boundary.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for row in source.rows:
        part = _part(row)
        if part is None:
            unusable += not row.started_at or row.started_at < limit
        elif part.start < boundary + SAME_PLAY and part.origin not in known:
            twin = parts.get(part.origin)
            if not twin or part.played > twin.played:
                parts[part.origin] = part

    plays, left_out = [], Counter()
    for play in _join(parts.values(), source):
        row = play.parts[0].row
        if play.stopped_at > boundary:
            continue
        if row.user_id not in source.user_names:
            left_out["user"] += 1
        elif row.item_type in LIVE_TV_ITEM_TYPES:
            left_out["live_tv"] += 1
        elif (row.user_id, row.item_id) in source.playing and play.stopped_at > source.loaded_at - _STILL_RUNNING:
            continue
        else:
            plays.append(play)
    return ImportCheck(plays, left_out["live_tv"], left_out["user"], unusable)


class PlaybackImport(SafeWriter):
    _backup_kind = "import"

    def __init__(self, db_path: Path, secret_key: str, sessions: UnsavedSessions, client: EmbyClient):
        super().__init__(db_path, secret_key, sessions)
        self._client = client
        self._changes = 0

    async def check(self) -> ImportCheck:
        """What an import would add right now."""
        source = await self._load()
        return await run_io(self._read, _find, source)

    async def recent_check(self) -> ImportCheck:
        """The same, but up to five minutes old, because reading a long history takes a while."""
        return await remember_for(self, ("check", self._changes), _RECENT_SECONDS, self.check, limit=1)

    async def run(self) -> ImportEntry | None:
        """Import what a fresh check finds. None if there is nothing to import."""
        async with self._exclusive():
            source = await self._load()
            if not (await run_io(self._read, _find, source)).plays:
                return None
            entry = await self._write_with_backup(self._add, source)
            self._changes += 1
            if entry:
                logger.info("Imported %s plays from Playback Reporting", entry.play_count)
            return entry

    async def remove(self) -> int | None:
        """Delete all imported plays. None if there are none."""
        async with self._exclusive():
            if not await self.log():
                return None
            removed = await self._write_with_backup(self._delete)
            self._changes += 1
            logger.info("Removed %s imported plays", removed)
            return removed

    async def log(self) -> list[ImportEntry]:
        """The imports that still have plays, latest first."""
        return await run_io(self._read, _entries)

    async def _load(self) -> _Source:
        now = datetime.now(timezone.utc)
        boundary = await run_io(self._read, _boundary, now)
        try:
            # With the day after it, to notice plays that continue past it
            rows = await self._client.get_playback_reporting_rows(boundary + SAME_PLAY)
            users, sessions = await asyncio.gather(self._client.get_users(), self._client.get_sessions())
            names = {u.id: u.name for u in users}
            wanted = {
                r.item_id for r in rows
                if r.item_id and r.user_id in names and r.item_type not in LIVE_TV_ITEM_TYPES
            }
            items = await self._client.get_played_items(sorted(wanted))
        except PlaybackReportingError as error:
            raise ChangeError(message_of(error)) from error
        except httpx.HTTPError as error:
            logger.warning("Could not read from Playback Reporting: %s", type(error).__name__)
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
                raise ChangeError(mark("Emby did not accept the API key.")) from error
            raise ChangeError(mark("Emby could not be reached.")) from error
        except IncompleteAnswerError as error:
            raise ChangeError(describe_problem(error)) from error
        except (ValueError, TypeError, AttributeError) as error:
            logger.warning("Unexpected answer while reading from Playback Reporting: %s", type(error).__name__)
            raise ChangeError(mark("Emby sent an unexpected answer.")) from error
        playing = {
            (s.user_id, s.now_playing_item.id) for s in sessions if s.user_id and s.now_playing_item
        }
        return _Source(now, rows, names, playing, {i.id: i for i in items})

    @staticmethod
    def _add(db: sqlite3.Connection, sessions: list[dict], source: _Source) -> ImportEntry | None:
        plays = _find(db, source).plays
        if not plays:
            return None
        now = datetime.now(timezone.utc).isoformat()
        for play in plays:
            history_id = db.execute(*insert_sql(play.record())).lastrowid
            db.executemany(
                "INSERT INTO play_origins (origin, history_id, user_id, imported_at) VALUES (?, ?, ?, ?)",
                [(p.origin, history_id, play.user_id, now) for p in play.parts],
            )
        starts = [p.started_at for p in plays]
        return ImportEntry(now, len(plays), min(starts).isoformat(), max(starts).isoformat())

    @staticmethod
    def _delete(db: sqlite3.Connection, sessions: list[dict]) -> int | None:
        # Origins of plays an admin deleted stay, so that they do not come back with another import.
        imported = "SELECT history_id FROM play_origins"
        db.execute("CREATE TEMP TABLE removed AS SELECT id FROM history WHERE id IN (" + imported + ")")
        db.execute("DELETE FROM play_origins WHERE history_id IN (SELECT id FROM removed)")
        return db.execute("DELETE FROM history WHERE id IN (SELECT id FROM removed)").rowcount or None


def _entries(db: sqlite3.Connection) -> list[ImportEntry]:
    return [ImportEntry(*row) for row in db.execute(
        """SELECT o.imported_at, COUNT(DISTINCT h.id), MIN(h.started_at), MAX(h.started_at)
           FROM play_origins o JOIN history h ON h.id = o.history_id
           GROUP BY o.imported_at ORDER BY o.imported_at DESC"""
    )]
