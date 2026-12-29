"""Changes to recorded data. Most need a backup and must not meet a play that is running or not saved yet, linking users does not.

Writes use their own connection: on the shared one, a commit or rollback by the
poller could land in the middle of a change.
"""

import asyncio
import logging
import shutil
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import AsyncIterator, Callable, Iterator, Protocol, TypeVar

from empulse.backups import BackupKind, backup_root, create_backup, run_io
from empulse.i18n import mark
from empulse.version import get_version

logger = logging.getLogger("empulse.safe_write")

T = TypeVar("T")


class UnsavedSessions(Protocol):
    """The snapshot safe writes need and the lock that keeps it stable."""

    lock: asyncio.Lock

    def get_unsaved_sessions(self) -> list[dict]: ...


class ChangeError(Exception):
    """Nothing was changed. The message is safe to show."""


class SafeWriter:
    """Base of services that change recorded data. A change is a function that gets
    the connection, the sessions whose play is still to be written and its own arguments, in one transaction."""

    _backup_kind: BackupKind

    def __init__(self, db_path: Path, secret_key: str, sessions: UnsavedSessions):
        self._db_path = db_path.resolve()
        self._secret_key = secret_key
        self._sessions = sessions
        self._busy = asyncio.Lock()

    @asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[None]:
        if self._busy.locked():
            raise ChangeError(mark("Another change is still running."))
        async with self._busy:
            yield

    async def _write_with_backup(self, change: Callable[..., T | None], *args) -> T | None:
        """Keep only the backup of the last change. None as the result means nothing was changed."""
        earlier = set(backup_root(self._db_path).glob(f"{self._backup_kind}-*"))
        try:
            release = get_version()
            backup = await run_io(
                create_backup, self._db_path, release, release, self._secret_key, self._backup_kind
            )
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            logger.exception("The %s was not started, the backup failed", self._backup_kind)
            raise ChangeError(mark("The backup failed, so nothing was changed. See the server log.")) from error
        # Without a change, the backup of the last one stays the latest. A cancelled
        # request keeps its backup, because the change may have been saved.
        try:
            result = await self._write_exclusively(change, *args)
        except ChangeError:
            await self._discard(backup, earlier)
            raise
        if result is None:
            await self._discard(backup, earlier)
            return None
        for old in earlier - {backup}:
            await run_io(shutil.rmtree, old, True)
        return result

    @staticmethod
    async def _discard(backup: Path, earlier: set[Path]) -> None:
        if backup not in earlier:  # an identical earlier one may have been reused
            await run_io(shutil.rmtree, backup, True)

    async def _write_exclusively(self, change: Callable[..., T], *args) -> T:
        # Held so that no play starts, continues or ends in between: a session keeps
        # its play time in memory and would write the old total back.
        async with self._sessions.lock:
            try:
                return await run_io(self._write, change, self._sessions.get_unsaved_sessions(), *args)
            except sqlite3.Error as error:
                logger.exception("The change failed and was rolled back")
                raise ChangeError(mark("It failed and nothing was changed. See the server log.")) from error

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
