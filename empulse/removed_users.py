"""Delete everything Empulse holds about a user who no longer exists in Emby."""

import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

import httpx

from empulse.database import get_db
from empulse.db import history as history_db, users as users_db
from empulse.emby.client import EmbyClient
from empulse.i18n import mark
from empulse.linked_users import leave_person
from empulse.safe_write import UnsavedSessions, ChangeError, SafeWriter

logger = logging.getLogger("empulse.removed_users")


class RemovedUsers(SafeWriter):
    _backup_kind = "deletion"

    def __init__(
        self, db_path: Path, secret_key: str, sessions: UnsavedSessions,
        client: EmbyClient, *, client_of: Callable[[str | None], EmbyClient | None] | None = None,
    ):
        """*client_of* finds the connected server of a user, if there are several."""
        self._client_of = client_of
        super().__init__(db_path, secret_key, sessions)
        self._client = client

    async def delete(self, user_id: str) -> None:
        """Delete the user and all their plays, if Emby confirms right now that they are gone."""
        async with self._exclusive():
            await self._refresh_presence(user_id)
            user = await users_db.get_user(get_db(), user_id)
            _check_deletable(user, user_id, self._sessions.get_unsaved_sessions())
            plays = await self._write_with_backup(_delete, user_id)
            logger.info("Deleted removed user %s with %s plays", user_id, plays)

    async def _refresh_presence(self, user_id: str) -> None:
        client = self._client
        if self._client_of:
            user = await users_db.get_user(get_db(), user_id)
            if user and not user["server_id"]:
                raise ChangeError(mark("The server of this user is not known. Nothing was deleted."))
            client = self._client_of(user["server_id"]) if user else None
            if not client:
                raise ChangeError(mark("This user's server is not connected. Nothing was deleted."))
        try:
            emby_users = await client.get_users()
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("Could not ask Emby for its users: %s", error)
            emby_users = []
        if not await users_db.mark_and_log_out_removed_users(
            get_db(), emby_users, pinned_server=client.server_id if self._client_of else None,
            may_be_copy=bool(self._client_of) and client.may_be_copy(),
        ):
            raise ChangeError(mark("Emby could not be reached, so nothing was deleted."))


def _check_deletable(user: dict | sqlite3.Row | None, user_id: str, sessions: list[dict]) -> None:
    if user is None or user["presence"] != "removed":
        raise ChangeError(mark("This user still exists in Emby or cannot be checked. Nothing was deleted."))
    if any(s.get("user_id") == user_id for s in sessions):
        raise ChangeError(mark("Still streaming. Try again later."))


def _delete(db: sqlite3.Connection, sessions: list[dict], user_id: str) -> int:
    user = db.execute("SELECT presence FROM users WHERE emby_user_id = ?", [user_id]).fetchone()
    _check_deletable(user, user_id, sessions)
    db.execute(
        "DELETE FROM play_time_changes WHERE history_id IN (SELECT id FROM history WHERE user_id = ?)",
        [user_id],
    )
    db.execute("DELETE FROM play_time_repairs WHERE id NOT IN (SELECT repair_id FROM play_time_changes)")
    # Before the origins go, or imported plays would pass for own ones
    db.execute(history_db.keep_import_boundary_sql("user_id = ?"), [user_id])
    db.execute("DELETE FROM play_origins WHERE user_id = ?", [user_id])
    db.execute("DELETE FROM review_hidden WHERE user_id = ?", [user_id])
    db.execute("DELETE FROM login_sessions WHERE emby_user_id = ?", [user_id])
    leave_person(db, user_id)
    db.execute("DELETE FROM users WHERE emby_user_id = ?", [user_id])
    return db.execute("DELETE FROM history WHERE user_id = ?", [user_id]).rowcount
