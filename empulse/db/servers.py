"""The Emby servers this database knows, recognised by the ID Emby gives itself."""

import logging
from collections.abc import Awaitable, Callable

import aiosqlite

from empulse.emby.server import KnownServer, UnknownServerError

logger = logging.getLogger("empulse.servers")


async def recognise(
    db: aiosqlite.Connection, emby_id: str, load_user_ids: Callable[[], Awaitable[list[str]]]
) -> KnownServer:
    """The server with this ID, which is added if it is new.

    *load_user_ids* gets the IDs of its users as Emby has them. Only an unknown server is asked:
    one with users of a known server is that server, which got a new ID, such as by a new
    installation.
    """
    known = await _find(db, emby_id)
    if known:
        return known
    user_ids = await load_user_ids()
    if not user_ids:
        raise UnknownServerError("Emby sent no users, so its server cannot be recognised")

    servers = await db.execute_fetchall("SELECT id, emby_id, id_prefix FROM servers ORDER BY id")
    users = {(r[0], r[1]) for r in await db.execute_fetchall("SELECT server_id, emby_user_id FROM users")}
    for number, old_id, prefix in servers:
        if any((old_id, prefix + user_id) in users for user_id in user_ids):
            await db.execute("UPDATE users SET server_id = ? WHERE server_id = ?", [emby_id, old_id])
            await db.execute("UPDATE servers SET emby_id = ? WHERE id = ?", [emby_id, number])
            await db.commit()
            logger.info("Server %s has a new ID in Emby", number)
            return KnownServer(number, prefix)

    # Users can also be known from before the ID of their server was stored
    known_users = {user_id for _, user_id in users}
    is_further = bool(servers or users) and known_users.isdisjoint(user_ids)
    # One statement, because several requests can meet a new server at the same time
    await db.execute(
        """INSERT OR IGNORE INTO servers (id, emby_id, id_prefix)
           SELECT number, :emby_id, CASE WHEN :is_further THEN 's' || number || '-' ELSE '' END
           FROM (SELECT MAX(COALESCE(MAX(id), 0) + 1, CASE WHEN :is_further THEN 2 ELSE 1 END) AS number
                 FROM servers)""",
        {"emby_id": emby_id, "is_further": is_further},
    )
    await db.commit()
    return await _find(db, emby_id)


async def _find(db: aiosqlite.Connection, emby_id: str) -> KnownServer | None:
    cursor = await db.execute("SELECT id, id_prefix FROM servers WHERE emby_id = ?", [emby_id])
    row = await cursor.fetchone()
    return KnownServer(*row) if row else None


async def add_earlier_servers(db: aiosqlite.Connection) -> None:
    """Add the servers of users from before the table existed. Their IDs have no prefix."""
    await db.execute(
        """INSERT OR IGNORE INTO servers (emby_id, id_prefix)
           SELECT server_id, '' FROM users WHERE NULLIF(server_id, '') IS NOT NULL
           GROUP BY server_id ORDER BY MAX(presence = 'present') DESC, server_id"""
    )


async def assign_plays(db: aiosqlite.Connection) -> None:
    """Give plays without a server that of their user, if it is known. Does not commit."""
    await db.execute(
        """UPDATE history SET server_id = u.number
           FROM (SELECT emby_user_id, s.id AS number FROM users JOIN servers s ON s.emby_id = users.server_id) u
           WHERE history.server_id IS NULL AND history.user_id = u.emby_user_id"""
    )
