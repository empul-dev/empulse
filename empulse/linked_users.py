"""Link users who are the same person, and undo it.

Only person_id is ever changed. Which user a play belongs to stays in history.user_id, so no recorded play can be
lost, and an admin can link or unlink again. That is why no backup is made, unlike for other changes to recorded data.
"""

import logging
import sqlite3
from collections.abc import Iterable

from empulse.db.persons import SETTLE
from empulse.i18n import mark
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
        raise ChangeError(mark("Select at least two users."))
    found = [db.execute("SELECT person_id FROM users WHERE emby_user_id = ?", [i]).fetchone() for i in user_ids]
    if None in found:
        raise ChangeError(mark("One of these users does not exist any more."))
    if any(row["person_id"] for row in found):
        raise ChangeError(mark("One of these users is linked already."))
    any_id = min(user_ids)  # only marks who belongs together, until the main user is chosen
    db.executemany("UPDATE users SET person_id = ? WHERE emby_user_id = ?", [(any_id, i) for i in user_ids])
    _settle(db)
    return db.execute("SELECT person_id FROM users WHERE emby_user_id = ?", [any_id]).fetchone()[0]


def _unlink(db: sqlite3.Connection, sessions: list[dict], user_id: str) -> None:
    db.execute(
        "UPDATE users SET person_id = NULL WHERE person_id = (SELECT person_id FROM users WHERE emby_user_id = ?)",
        [user_id],
    )
    _settle(db)


def leave_person(db: sqlite3.Connection, user_id: str) -> None:
    """Take one user out of their person, whose other users stay linked if there are several."""
    db.execute("UPDATE users SET person_id = NULL WHERE emby_user_id = ?", [user_id])
    _settle(db)


def _settle(db: sqlite3.Connection) -> None:
    for sql in SETTLE:
        db.execute(sql)
