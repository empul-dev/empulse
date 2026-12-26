"""Persons: users an admin has linked because they are the same human being. See docs/adr/0006.

users.person_id is the same for all users of a person: the ID of one of them, the main user, whose name and
picture stand for all. It is NULL for everyone who is not linked. history.person_id repeats it, so that
statistics can group by it. The views have both as "person", which is the user_id without a link.
"""

import aiosqlite

from empulse.db.servers import GONE_WHEN_LAST_ASKED
from empulse.play_scope import PlayScope

# The main user is the one on the first of the servers, who was there first. Someone left alone is no longer linked.
_CHOOSE_MAIN_USERS = """
    WITH linked AS (
        SELECT u.id, COUNT(*) OVER (PARTITION BY u.person_id) AS users,
               FIRST_VALUE(u.emby_user_id) OVER (PARTITION BY u.person_id ORDER BY s.id IS NULL, s.id, u.id) AS main
        FROM users u LEFT JOIN servers s ON s.emby_id = u.server_id WHERE u.person_id IS NOT NULL)
    UPDATE users SET person_id = CASE WHEN linked.users > 1 THEN linked.main END
    FROM linked WHERE linked.id = users.id"""
_SYNC_PLAYS = """UPDATE history SET person_id = u.person_id FROM users u
                WHERE u.emby_user_id = history.user_id AND u.person_id IS NOT history.person_id"""
# To run in this order after every change of who is linked, which only has to give the users of a person the same
# person_id. They do not commit.
SETTLE = (_CHOOSE_MAIN_USERS, _SYNC_PLAYS)


async def get_person_scope(db: aiosqlite.Connection, user_id: str) -> PlayScope:
    """The plays of the person this user is. The main user comes first.

    A user who is not in Emby opens no server, also if that is not certain: they were gone before their server was
    disconnected, or it could be a copy of one that is down."""
    rows = await db.execute_fetchall(
        f"""SELECT emby_user_id, {GONE_WHEN_LAST_ASKED} OR is_missing AS is_gone FROM users
           WHERE emby_user_id = ? OR person_id = (SELECT person_id FROM users WHERE emby_user_id = ?)
           ORDER BY emby_user_id <> person_id, emby_user_id""",
        [user_id, user_id],
    )
    return PlayScope(
        tuple(row["emby_user_id"] for row in rows) or (user_id,),
        tuple(row["emby_user_id"] for row in rows if row["is_gone"]),
    )


async def get_user_ids(db: aiosqlite.Connection, user_id: str) -> tuple[str, ...]:
    """All users of the person this user is, the main one first. Only the given one without a link."""
    return (await get_person_scope(db, user_id)).user_ids


async def with_person_names(db: aiosqlite.Connection, rows: list[dict]) -> list[dict]:
    """The rows of a ranking by person. A name comes from one of the plays, which can be of any user of a person."""
    names = dict(await db.execute_fetchall("SELECT emby_user_id, username FROM users WHERE emby_user_id = person_id"))
    return [{**row, "user_name": names.get(row["user_id"]) or row["user_name"]} for row in rows]
