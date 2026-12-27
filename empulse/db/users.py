import logging
from collections import defaultdict
from itertools import groupby

import aiosqlite

from empulse.db.cached import cached
from empulse.db.persons import get_user_ids
from empulse.db.servers import GONE_WHEN_LAST_ASKED, UNCLAIMED
from empulse.emby.models import EmbyUser
from empulse.models import Presence
from empulse.play_scope import PlayScope

logger = logging.getLogger("empulse.users")


async def upsert_user(db: aiosqlite.Connection, data: dict):
    # The server ID of a known user stays, see mark_and_log_out_removed_users. Only one who was taken
    # for a removed user of another server gets the one where they are.
    # Admins are enabled by signing in. If their server is not the first any more, that does not count.
    # Nor does being enabled by an admin before that, because the two cannot be told apart.
    await db.execute(
        f"""INSERT INTO users (emby_user_id, username, is_admin, thumb_url, last_seen, server_id)
           VALUES (:emby_user_id, :username, :is_admin, :thumb_url, :last_seen, :server_id)
           ON CONFLICT(emby_user_id) DO UPDATE SET
             username = excluded.username,
             enabled = users.enabled AND (:is_first_server OR NOT users.is_admin),
             is_admin = excluded.is_admin,
             thumb_url = excluded.thumb_url,
             server_id = CASE WHEN {GONE_WHEN_LAST_ASKED}
                         THEN COALESCE(excluded.server_id, users.server_id) ELSE users.server_id END,
             presence = 'present',
             was_removed = 0,
             is_missing = 0,
             last_seen = COALESCE(excluded.last_seen, users.last_seen)""",
        {"server_id": None, **data},
    )
    await db.commit()


def name_key(username: str) -> str:
    """Equal for two spellings of a name that Emby takes for the same user."""
    return username.strip().casefold()


async def get_servers_with_name(db: aiosqlite.Connection, username: str) -> set[str]:
    """The Emby IDs of the servers that had a user with this name when they were last asked."""
    rows = await db.execute_fetchall(
        "SELECT server_id, username FROM users WHERE presence = 'present' AND NOT is_missing AND server_id IS NOT NULL AND username IS NOT NULL")
    return {row["server_id"] for row in rows if name_key(row["username"]) == name_key(username)}


async def revoke_sessions(db: aiosqlite.Connection, user_ids: list[str], role: str | None = None) -> None:
    """Log these users out, or only where they are signed in with this role. Does not commit."""
    await db.executemany(
        "UPDATE login_sessions SET revoked = 1 WHERE revoked = 0 AND emby_user_id = ? AND role = COALESCE(?, role)",
        [(user_id, role) for user_id in user_ids])


async def mark_and_log_out_removed_users(
    db: aiosqlite.Connection, emby_users: list[EmbyUser], *,
    pinned_server: str | None = None, may_be_copy: bool = False,
) -> bool:
    """Note which known users are gone from Emby, given all its users. False if the answer is unusable.

    Known users are grouped by the server they were last seen on. If a whole group is gone, Emby
    is another server now, which says nothing about whether they were removed. If only some are
    gone, it is their server, even when it has a new ID or theirs is from before IDs were stored.

    *may_be_copy*: the server that has the final say about its users could be another one that is
    down. Until that is settled, those who are missing are only logged out and open their server to nobody
    they are linked to.
    """
    emby_ids = {u.id for u in emby_users}
    server_id = next((u.server_id for u in emby_users if u.server_id), None)
    if server_id is None:
        logger.warning("Emby sent no users or no server ID, so removed users cannot be recognised")
        return False
    groups = defaultdict(list)
    for row in await db.execute_fetchall(
        f"SELECT server_id, emby_user_id, presence, {UNCLAIMED} AS is_unclaimed FROM users"
    ):
        groups[row["server_id"]].append(row)
    changes = []
    found = []
    missing = []
    for old_server_id, known in groups.items():
        if pinned_server:
            # Those without a server can be from one that has not answered yet
            is_this_server = old_server_id == pinned_server
        else:
            is_this_server = any(
                row["emby_user_id"] in emby_ids and (old_server_id in (None, server_id) or not row["is_unclaimed"])
                for row in known
            )
        for row in known:
            presence: Presence
            if row["emby_user_id"] in emby_ids and (is_this_server or row["is_unclaimed"]):
                found.append(row["emby_user_id"])
                presence, new_server_id = "present", server_id
            elif is_this_server:
                missing.append(row["emby_user_id"])
                if may_be_copy:
                    continue
                presence, new_server_id = "removed", server_id
            elif pinned_server:
                continue
            else:
                presence, new_server_id = "other_server", old_server_id
            if (presence, new_server_id) != (row["presence"], old_server_id):
                changes.append((presence, new_server_id, presence, row["emby_user_id"]))
    if changes:
        await db.executemany(
            """UPDATE users SET presence = ?, server_id = ?,
                      was_removed = ? = 'other_server' AND (was_removed OR presence = 'removed')
               WHERE emby_user_id = ?""", changes)
    # Only what changes, because every write empties the cache of the statistics
    await db.executemany(
        "UPDATE users SET is_missing = ? WHERE emby_user_id = ? AND is_missing IS NOT ?",
        [(is_missing, i, is_missing) for is_missing, ids in enumerate((found, missing)) for i in ids])
    await revoke_sessions(db, missing)
    await db.commit()
    return True


async def mark_users_of_disconnected_servers(db: aiosqlite.Connection, connected: list[str]) -> None:
    """Nobody can say any more whether they exist. The sync of their server does, once it is back."""
    marks = ", ".join("?" * len(connected))
    await db.execute(
        f"""UPDATE users SET was_removed = presence = 'removed', presence = 'other_server'
            WHERE presence <> 'other_server' AND server_id IS NOT NULL AND server_id NOT IN ({marks})""", connected,
    )
    await db.commit()


async def get_users_without_server(db: aiosqlite.Connection) -> list[str]:
    return [row[0] for row in await db.execute_fetchall("SELECT emby_user_id FROM users WHERE server_id IS NULL")]


async def mark_as_removed(db: aiosqlite.Connection, user_ids: list[str], server_id: str) -> None:
    """Take users without a server for removed ones of this server."""
    await db.executemany(
        "UPDATE users SET presence = 'removed', server_id = ? WHERE server_id IS NULL AND emby_user_id = ?",
        [(server_id, user_id) for user_id in user_ids],
    )
    await revoke_sessions(db, user_ids)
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


async def update_user_stats(db: aiosqlite.Connection, user_id: str, duration: int, stopped_at: str):
    """Add a play that ended at *stopped_at*, which can be a while ago."""
    await db.execute(
        """UPDATE users SET
             total_plays = total_plays + 1,
             total_duration = total_duration + ?,
             last_seen = MAX(COALESCE(datetime(last_seen), ''), datetime(?))
           WHERE emby_user_id = ?""",
        [duration, stopped_at, user_id],
    )
    await db.commit()


# Derive total_plays/total_duration from the counted plays (the single source of
# truth) rather than the stored counter columns, which drift and can accumulate
# absurd values (e.g. pre-cap zombie sessions). ponytail: counter columns left
# in place but no longer read.
def _user_select(only: str = "") -> str:
    """*only* limits the plays that are added up, so that one user does not cost as much as all."""
    return f"""
    SELECT u.id, u.emby_user_id, u.person_id, u.username, u.is_admin, u.enabled, u.server_id, s.id AS server_number, u.presence,
           u.thumb_url, u.last_seen,
           COALESCE(cp.plays, 0) AS total_plays,
           COALESCE(cp.duration, 0) AS total_duration
    FROM users u
    LEFT JOIN servers s ON s.emby_id = u.server_id
    LEFT JOIN (SELECT user_id, COUNT(*) AS plays, SUM(duration_seconds) AS duration
               FROM recorded_plays {only} GROUP BY user_id) cp
      ON cp.user_id = u.emby_user_id
"""


USER_SORT_COLUMNS = {
    "user": "person_name COLLATE NOCASE",
    "plays": "person_plays",
    "duration": "person_duration",
    # Normalise: logins store ISO "T…+00:00", playback stores "YYYY-MM-DD HH:MM:SS".
    "last_seen": "person_last_seen",
}


async def _get_persons(db: aiosqlite.Connection, plays: str, where: str, params: list, order: str) -> list[dict]:
    """Each person under the ID and name of their main user, with the totals of the users *where* finds, and these as "users".

    *plays*, *where* and *order* are SQL from this module."""
    rows = await db.execute_fetchall(
        f"""WITH found AS ({_user_select(plays)} {where})
            SELECT found.*, COALESCE(found.person_id, found.emby_user_id) AS person,
                   COALESCE(main.username, found.username) AS person_name,
                   SUM(found.total_plays) OVER person AS person_plays, SUM(found.total_duration) OVER person AS person_duration,
                   MAX(datetime(found.last_seen)) OVER person AS person_last_seen, MIN(found.id) OVER person AS person_order
            FROM found LEFT JOIN users main ON main.emby_user_id = found.person_id
            WINDOW person AS (PARTITION BY COALESCE(found.person_id, found.emby_user_id))
            ORDER BY {order}, person_order, server_number IS NULL, server_number, found.id""",
        params,
    )
    persons = []
    for person_id, group in groupby(rows, key=lambda row: row["person"]):
        users = [dict(row) for row in group]
        first = users[0]
        persons.append({
            "emby_user_id": person_id, "username": first["person_name"],
            "total_plays": first["person_plays"], "total_duration": first["person_duration"],
            "last_seen": first["last_seen"] if len(users) == 1 else first["person_last_seen"],
            "users": users,
        })
    return persons


@cached
async def get_all_users(
    db: aiosqlite.Connection, scope: PlayScope, sort_by: str = "plays", sort_order: str = "desc"
) -> list[dict]:
    """For admins only. One row for each person, with their users on the chosen server, if there is one."""
    col = USER_SORT_COLUMNS.get(sort_by, USER_SORT_COLUMNS["plays"])
    direction = "ASC" if sort_order == "asc" else "DESC"
    return await _get_persons(
        db, "", "WHERE ? IS NULL OR s.id = ?", [scope.server, scope.server],
        f"{col} {direction}, person_name COLLATE NOCASE",
    )


@cached
async def get_person(db: aiosqlite.Connection, user_id: str) -> dict | None:
    """The person this user is, with all their users."""
    user_ids = await get_user_ids(db, user_id)
    marks = ", ".join("?" * len(user_ids))
    found = await _get_persons(
        db, f"WHERE user_id IN ({marks})", f"WHERE u.emby_user_id IN ({marks})", [*user_ids, *user_ids], "person_name")
    return found[0] if found else None


@cached
async def get_user(db: aiosqlite.Connection, emby_user_id: str) -> dict | None:
    """Only this user, also if they are linked."""
    cursor = await db.execute(
        _user_select("WHERE user_id = ?")
        + " WHERE u.emby_user_id = ?", [emby_user_id, emby_user_id]
    )
    row = await cursor.fetchone()
    return dict(row) if row else None
