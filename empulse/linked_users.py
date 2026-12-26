"""Link users who are the same person, and undo it.

Only person_id is ever changed, which says nothing that cannot be derived again: which user a play belongs to
stays in history.user_id. That is why no backup is made, unlike for other changes to recorded data.
"""

import logging
import sqlite3
from collections.abc import Iterable

from empulse.db.persons import SYNC_PLAYS
from empulse.safe_write import ChangeError, SafeWriter

logger = logging.getLogger("empulse.linked_users")


class LinkedUsers(SafeWriter):
    async def link(self, user_ids: Iterable[str]) -> None:
        """Make one person of users who are not linked yet."""
        async with self._exclusive():
            person_id = await self._write_exclusively(_link, set(user_ids))
            logger.info("Linked users to the person %s", person_id)

    async def unlink(self, user_id: str) -> None:
        """Make every user of this person one of their own again."""
        async with self._exclusive():
            await self._write_exclusively(_unlink, user_id)
            logger.info("Unlinked the users of the person %s", user_id)


def _link(db: sqlite3.Connection, sessions: list[dict], user_ids: set[str]) -> str:
    if len(user_ids) < 2:
        raise ChangeError("Select at least two users.")
    found = [db.execute("SELECT person_id FROM users WHERE emby_user_id = ?", [i]).fetchone() for i in user_ids]
    if None in found:
        raise ChangeError("One of these users does not exist any more.")
    if any(row["person_id"] for row in found):
        raise ChangeError("One of these users is linked already.")
    return _make_person(db, user_ids)


def _unlink(db: sqlite3.Connection, sessions: list[dict], user_id: str) -> None:
    db.execute(
        "UPDATE users SET person_id = NULL WHERE person_id = (SELECT person_id FROM users WHERE emby_user_id = ?)",
        [user_id],
    )
    db.execute(SYNC_PLAYS)


def _make_person(db: sqlite3.Connection, user_ids: Iterable[str]) -> str:
    """The main user is the one on the first of the servers, who was there first."""
    marks = ", ".join("?" * len(ids := list(user_ids)))
    [person_id] = db.execute(
        f"""SELECT u.emby_user_id FROM users u LEFT JOIN servers s ON s.emby_id = u.server_id
            WHERE u.emby_user_id IN ({marks}) ORDER BY s.id IS NULL, s.id, u.id LIMIT 1""", ids,
    ).fetchone()
    db.execute(f"UPDATE users SET person_id = ? WHERE emby_user_id IN ({marks})", [person_id, *ids])
    db.execute(SYNC_PLAYS)
    return person_id


def leave_person(db: sqlite3.Connection, user_id: str) -> None:
    """Take one user out of their person, whose other users stay linked if there are several."""
    others = [row[0] for row in db.execute(
        """SELECT emby_user_id FROM users
           WHERE person_id = (SELECT person_id FROM users WHERE emby_user_id = :id) AND emby_user_id <> :id""",
        {"id": user_id},
    )]
    _unlink(db, [], user_id)
    if len(others) > 1:
        _make_person(db, others)
