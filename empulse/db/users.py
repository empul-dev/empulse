import logging
from collections import defaultdict

import aiosqlite

from empulse.db.cached import cached
from empulse.emby.models import EmbyUser
from empulse.models import Presence

logger = logging.getLogger("empulse.users")


async def upsert_user(db: aiosqlite.Connection, data: dict):
    # The server ID of a known user stays, see mark_and_log_out_removed_users
    await db.execute(
        """INSERT INTO users (emby_user_id, username, is_admin, thumb_url, last_seen, server_id)
           VALUES (:emby_user_id, :username, :is_admin, :thumb_url, :last_seen, :server_id)
           ON CONFLICT(emby_user_id) DO UPDATE SET
             username = excluded.username,
             is_admin = excluded.is_admin,
             thumb_url = excluded.thumb_url,
             presence = 'present',
             last_seen = COALESCE(excluded.last_seen, users.last_seen)""",
        {"server_id": None, **data},
    )
    await db.commit()


async def mark_and_log_out_removed_users(
    db: aiosqlite.Connection, emby_users: list[EmbyUser], *, pinned_server: str | None = None
) -> bool:
    """Note which known users are gone from Emby, given all its users. False if the answer is unusable.

    Known users are grouped by the server they were last seen on. If a whole group is gone, Emby
    is another server now, which says nothing about whether they were removed. If only some are
    gone, it is their server, even when it has a new ID or theirs is from before IDs were stored.
    """
    emby_ids = {u.id for u in emby_users}
    server_id = next((u.server_id for u in emby_users if u.server_id), None)
    if server_id is None:
        logger.warning("Emby sent no users or no server ID, so removed users cannot be recognised")
        return False
    groups = defaultdict(list)
    for row in await db.execute_fetchall("SELECT server_id, emby_user_id, presence FROM users"):
        groups[row["server_id"]].append(row)
    changes = []
    for old_server_id, known in groups.items():
        is_this_server = any(row["emby_user_id"] in emby_ids for row in known)
        if pinned_server:
            if old_server_id is None:
                # The others can be from a server that has not answered yet
                known = [row for row in known if row["emby_user_id"] in emby_ids]
            elif old_server_id != pinned_server:
                continue
            is_this_server = True
        new_server_id = server_id if is_this_server else old_server_id
        missing: Presence = "removed" if is_this_server else "other_server"
        for row in known:
            presence: Presence = "present" if row["emby_user_id"] in emby_ids else missing
            if (presence, new_server_id) != (row["presence"], old_server_id):
                changes.append((presence, new_server_id, row["emby_user_id"]))
    if changes:
        await db.executemany("UPDATE users SET presence = ?, server_id = ? WHERE emby_user_id = ?", changes)
    await db.execute(
        """UPDATE login_sessions SET revoked = 1 WHERE revoked = 0
           AND emby_user_id IN (SELECT emby_user_id FROM users WHERE presence = 'removed')"""
    )
    await db.commit()
    return True


async def mark_users_of_disconnected_servers(db: aiosqlite.Connection, connected: list[str]) -> None:
    """Nobody can say any more whether they exist. The sync of their server does, once it is back."""
    marks = ", ".join("?" * len(connected))
    await db.execute(
        f"""UPDATE users SET presence = 'other_server'
            WHERE presence <> 'other_server' AND server_id IS NOT NULL AND server_id NOT IN ({marks})""", connected,
    )
    await db.commit()


async def set_user_enabled(db: aiosqlite.Connection, emby_user_id: str, enabled: bool):
    await db.execute(
        "UPDATE users SET enabled = ? WHERE emby_user_id = ?",
        [1 if enabled else 0, emby_user_id],
    )
    await db.commit()


async def is_user_enabled(db: aiosqlite.Connection, emby_user_id: str) -> bool:
    cursor = await db.execute(
        "SELECT enabled FROM users WHERE emby_user_id = ?", [emby_user_id]
    )
    row = await cursor.fetchone()
    return bool(row and row[0])


async def update_user_stats(db: aiosqlite.Connection, user_id: str, duration: int):
    await db.execute(
        """UPDATE users SET
             total_plays = total_plays + 1,
             total_duration = total_duration + ?,
             last_seen = datetime('now')
           WHERE emby_user_id = ?""",
        [duration, user_id],
    )
    await db.commit()


# Derive total_plays/total_duration from the counted plays (the single source of
# truth) rather than the stored counter columns, which drift and can accumulate
# absurd values (e.g. pre-cap zombie sessions). ponytail: counter columns left
# in place but no longer read.
def _user_select(only: str = "") -> str:
    """*only* limits the plays that are added up, so that one user does not cost as much as all."""
    return f"""
    SELECT u.id, u.emby_user_id, u.username, u.is_admin, u.enabled, u.server_id, u.presence,
           u.thumb_url, u.last_seen,
           COALESCE(cp.plays, 0) AS total_plays,
           COALESCE(cp.duration, 0) AS total_duration
    FROM users u
    LEFT JOIN (SELECT user_id, COUNT(*) AS plays, SUM(duration_seconds) AS duration
               FROM recorded_plays {only} GROUP BY user_id) cp
      ON cp.user_id = u.emby_user_id
"""


USER_SORT_COLUMNS = {
    "user": "u.username COLLATE NOCASE",
    "plays": "total_plays",
    "duration": "total_duration",
    # Normalise: logins store ISO "T…+00:00", playback stores "YYYY-MM-DD HH:MM:SS".
    "last_seen": "datetime(u.last_seen)",
}


@cached
async def get_all_users(
    db: aiosqlite.Connection, sort_by: str = "plays", sort_order: str = "desc"
) -> list[dict]:
    col = USER_SORT_COLUMNS.get(sort_by, USER_SORT_COLUMNS["plays"])
    direction = "ASC" if sort_order == "asc" else "DESC"
    cursor = await db.execute(
        _user_select() + f" ORDER BY {col} {direction}, u.username COLLATE NOCASE"
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


@cached
async def get_user(db: aiosqlite.Connection, emby_user_id: str) -> dict | None:
    cursor = await db.execute(
        _user_select("WHERE user_id = ?")
        + " WHERE u.emby_user_id = ?", [emby_user_id, emby_user_id]
    )
    row = await cursor.fetchone()
    return dict(row) if row else None
