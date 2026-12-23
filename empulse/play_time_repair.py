"""Find plays counted longer than they lasted, repair them and undo repairs.

Up to 0.2.22 a jump of the playback position could be counted as play time. A play
cannot have more play time than the time from start to stop without its pauses, so
that is what a repair lowers it to. Only history.duration_seconds is ever changed.

Writes use their own connection: on the shared one, a commit or rollback by the
poller could land in the middle of a repair.
"""

import asyncio
import logging
import shutil
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator, Callable, Iterator, TypeVar

from empulse.activity.session_state import SessionStateTracker
from empulse.backups import backup_root, create_backup, run_io
from empulse.database import MIN_PLAY_SECONDS
from empulse.models import HistoryRecord
from empulse.version import get_version

logger = logging.getLogger("empulse.repair")

T = TypeVar("T")

# Rounding and the time between two polls can add up to a little more.
TOLERANCE_SECONDS = 60


class RepairError(Exception):
    """Nothing was changed. The message is safe to show."""


@dataclass(frozen=True)
class Change:
    history_id: int
    user_name: str | None
    title: str | None  # None once the play was deleted
    started_at: str | None
    old_seconds: int
    new_seconds: int
    undone_at: str | None = None


@dataclass(frozen=True)
class CheckResult:
    plays: list[Change]
    unusable: int  # start, stop or pauses do not fit together
    running: int

    @property
    def removed_seconds(self) -> int:
        return sum(p.old_seconds - p.new_seconds for p in self.plays)

    @property
    def no_longer_counted(self) -> int:
        return sum(p.new_seconds < MIN_PLAY_SECONDS <= p.old_seconds for p in self.plays)


@dataclass(frozen=True)
class RepairEntry:
    id: int
    created_at: str
    play_count: int
    removed_seconds: int
    undone: int
    restorable: int  # plays that still have the repaired value


@dataclass(frozen=True)
class UndoResult:
    restored: int
    skipped: int


def _title(row: sqlite3.Row) -> str:
    try:
        return HistoryRecord(
            id=0, session_key="", item_name=row["item_name"], series_name=row["series_name"],
            season_number=row["season_number"], episode_number=row["episode_number"],
            year=row["year"],
        ).title_short
    except ValueError:  # malformed row
        return str(row["item_name"])


def _play_time_limit(started_at: str, stopped_at: str, paused_seconds: int | None) -> int | None:
    """Longest possible play time in seconds, or None if the row does not add up."""
    try:
        start, stop = (
            time if time.tzinfo else time.replace(tzinfo=timezone.utc)
            for time in map(datetime.fromisoformat, (started_at, stopped_at))
        )
        limit = int((stop - start).total_seconds()) - (paused_seconds or 0)
    except (TypeError, ValueError):
        return None
    if start.year < 1970 or not isinstance(limit, int) or limit < 0:
        return None
    return limit


def _scan(db: sqlite3.Connection, running_ids: set[int]) -> CheckResult:
    plays, unusable, running = [], 0, 0
    for row in db.execute(
        """SELECT id, user_name, started_at, stopped_at, duration_seconds, paused_seconds,
                  item_name, series_name, season_number, episode_number, year
           FROM current_history ORDER BY started_at DESC, id DESC"""
    ):
        counted = row["duration_seconds"] or 0
        limit = _play_time_limit(row["started_at"], row["stopped_at"], row["paused_seconds"])
        if limit is None or not isinstance(counted, int):
            unusable += 1
        elif counted <= limit + TOLERANCE_SECONDS:
            continue
        elif row["id"] in running_ids:
            running += 1
        else:
            plays.append(Change(
                row["id"], row["user_name"], _title(row), row["started_at"],
                counted, limit,
            ))
    return CheckResult(plays, unusable, running)


class PlayTimeRepair:
    def __init__(self, db_path: Path, secret_key: str, sessions: SessionStateTracker):
        self._db_path = db_path.resolve()
        self._secret_key = secret_key
        self._sessions = sessions
        self._busy = asyncio.Lock()

    async def check(self) -> CheckResult:
        return await run_io(self._read, _scan, self._running_ids())

    async def repair(self) -> RepairEntry | None:
        """Repair what a fresh check finds. None if there is nothing to repair."""
        async with self._exclusive():
            if not (await self.check()).plays:
                return None
            earlier = set(backup_root(self._db_path).glob("repair-*"))
            try:
                release = get_version()
                backup = await run_io(
                    create_backup, self._db_path, release, release, self._secret_key, "repair"
                )
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                logger.exception("Repair not started, the backup failed")
                raise RepairError(
                    "The backup failed, so nothing was changed. See the server log."
                ) from error
            # Without a repair, the backup of the last one stays the latest. A cancelled
            # request keeps its backup, because the repair may have been saved.
            try:
                entry = await self._write_exclusively(self._apply)
            except RepairError:
                await self._discard(backup, earlier)
                raise
            if entry is None:
                await self._discard(backup, earlier)
                return None
            logger.info(
                "Repair %s lowered the play time of %s plays by %s seconds",
                entry.id, entry.play_count, entry.removed_seconds,
            )
            for old in earlier - {backup}:
                await run_io(shutil.rmtree, old, True)
            return entry

    async def undo(self, repair_id: int) -> UndoResult | None:
        """Put back the old values of one repair. None if there is no such repair."""
        async with self._exclusive():
            result = await self._write_exclusively(self._undo, repair_id)
            if result:
                logger.info(
                    "Undo of repair %s restored %s plays, skipped %s",
                    repair_id, result.restored, result.skipped,
                )
            return result

    async def log(self) -> list[RepairEntry]:
        """All repairs, latest first."""
        return await run_io(self._read, _entries)

    async def changes(self, repair_id: int) -> list[Change]:
        return await run_io(self._read, _changes, repair_id)

    def _running_ids(self) -> set[int]:
        return {s["history_id"] for s in self._sessions.get_all_sessions() if s.get("history_id")}

    @staticmethod
    async def _discard(backup: Path, earlier: set[Path]) -> None:
        if backup not in earlier:  # an identical earlier one may have been reused
            await run_io(shutil.rmtree, backup, True)

    @asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[None]:
        if self._busy.locked():
            raise RepairError("Another repair or undo is still running.")
        async with self._busy:
            yield

    async def _write_exclusively(self, change: Callable[..., T], *args) -> T:
        # Held so that no play starts, continues or ends in between: a session keeps
        # its play time in memory and would write the old total back.
        async with self._sessions.lock:
            try:
                return await run_io(self._write, change, self._running_ids(), *args)
            except sqlite3.Error as error:
                logger.exception("Repair or undo failed and was rolled back")
                raise RepairError("It failed and nothing was changed. See the server log.") from error

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._db_path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def _read(self, query: Callable[..., T], *args) -> T:
        with self._connect() as db:
            return query(db, *args)

    def _write(self, change: Callable[..., T], *args) -> T:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                result = change(db, *args)
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            return result

    @staticmethod
    def _apply(db: sqlite3.Connection, running_ids: set[int]) -> RepairEntry | None:
        found = _scan(db, running_ids)
        if not found.plays:
            return None
        now = datetime.now(timezone.utc).isoformat()
        repair_id = db.execute(
            "INSERT INTO play_time_repairs (created_at) VALUES (?)", [now]
        ).lastrowid
        db.executemany(
            "UPDATE history SET duration_seconds = ? WHERE id = ?",
            [(p.new_seconds, p.history_id) for p in found.plays],
        )
        db.executemany(
            "INSERT INTO play_time_changes (repair_id, history_id, old_seconds, new_seconds) "
            "VALUES (?, ?, ?, ?)",
            [(repair_id, p.history_id, p.old_seconds, p.new_seconds) for p in found.plays],
        )
        count = len(found.plays)
        return RepairEntry(
            id=repair_id, created_at=now, play_count=count,
            removed_seconds=found.removed_seconds, undone=0, restorable=count,
        )

    @staticmethod
    def _undo(
        db: sqlite3.Connection, running_ids: set[int], repair_id: int
    ) -> UndoResult | None:
        if not db.execute("SELECT 1 FROM play_time_repairs WHERE id = ?", [repair_id]).fetchone():
            return None
        now = datetime.now(timezone.utc).isoformat()
        restored = skipped = 0
        for change in db.execute(
            "SELECT history_id, old_seconds, new_seconds FROM play_time_changes "
            "WHERE repair_id = ? AND undone_at IS NULL", [repair_id],
        ).fetchall():
            history_id, old, new = change
            if history_id in running_ids or not db.execute(
                "UPDATE history SET duration_seconds = ? WHERE id = ? AND duration_seconds = ?",
                [old, history_id, new],
            ).rowcount:
                skipped += 1
                continue
            db.execute(
                "UPDATE play_time_changes SET undone_at = ? WHERE repair_id = ? AND history_id = ?",
                [now, repair_id, history_id],
            )
            restored += 1
        return UndoResult(restored, skipped)


def _entries(db: sqlite3.Connection) -> list[RepairEntry]:
    # TOTAL instead of SUM: corrupt huge values would overflow and hide every repair.
    return [RepairEntry(**row) for row in db.execute(
        """SELECT r.id, r.created_at, COUNT(*) AS play_count,
                  CAST(TOTAL(c.old_seconds - c.new_seconds) AS INTEGER) AS removed_seconds,
                  COUNT(c.undone_at) AS undone,
                  SUM(c.undone_at IS NULL AND h.duration_seconds IS c.new_seconds) AS restorable
           FROM play_time_repairs r
           JOIN play_time_changes c ON c.repair_id = r.id
           LEFT JOIN history h ON h.id = c.history_id
           GROUP BY r.id ORDER BY r.id DESC"""
    )]


def _changes(db: sqlite3.Connection, repair_id: int) -> list[Change]:
    return [
        Change(
            row["history_id"], row["user_name"], _title(row) if row["id"] else None,
            row["started_at"], row["old_seconds"], row["new_seconds"], row["undone_at"],
        )
        for row in db.execute(
            """SELECT c.*, h.id, h.user_name, h.started_at, h.item_name, h.series_name,
                      h.season_number, h.episode_number, h.year
                FROM play_time_changes c LEFT JOIN current_history h ON h.id = c.history_id
                WHERE c.repair_id = ?
                ORDER BY h.id IS NULL, h.started_at DESC, h.id DESC""", [repair_id],
        )
    ]
