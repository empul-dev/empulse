"""The Emby servers this database knows, recognised by the ID Emby gives itself."""

import logging
from collections.abc import Awaitable, Callable

import aiosqlite

from empulse.emby.server import PREFIX_FORMAT, KnownServer, ServerUsers, UnknownServerError

logger = logging.getLogger("empulse.servers")


async def recognise(
    db: aiosqlite.Connection, emby_id: str, load_users: Callable[[], Awaitable[ServerUsers]],
    *, connected: set[str] | None = None,
) -> KnownServer:
    """The server with this ID, which is added if it is new.

    Only an unknown server is asked for its users: one with users of a known server is that
    server, which got a new ID, such as by a new installation. Raises UnknownServerError if its
    users do not settle that, because what is decided here stays.
    """
    known = await _find(db, emby_id)
    if known:
        return known
    found = await load_users()
    if not found.ids:
        raise UnknownServerError("Emby sent no users, so its server cannot be recognised")

    servers = list(await db.execute_fetchall("SELECT id, emby_id, id_prefix FROM servers ORDER BY id"))
    users = {(r[0], r[1]) for r in await db.execute_fetchall("SELECT server_id, emby_user_id FROM users")}
    # A clone can have every user of a server that is still connected.
    matches = []
    for number, old_id, prefix in servers:
        if connected and old_id in connected:
            continue
        server = KnownServer(number, prefix)
        if any((old_id, server.add_prefix(user_id)) in users for user_id in found.ids):
            matches.append((old_id, server))
    if len(matches) > 1:
        raise UnknownServerError("Users match multiple earlier Emby servers. Cannot determine ownership.")
    if matches:
        old_id, server = matches[0]
        number = server.number
        await db.execute("UPDATE users SET server_id = ? WHERE server_id = ?", [emby_id, old_id])
        await db.execute("UPDATE servers SET emby_id = ? WHERE id = ?", [emby_id, number])
        await db.commit()
        logger.info("Server %s has a new ID in Emby", number)
        return server

    # Users can also be known from before the ID of their server was stored
    unprefixed_claimed = any(not prefix for _, _, prefix in servers)
    has_earlier_users = not unprefixed_claimed and any((None, user_id) in users for user_id in found.ids)
    is_further = bool(servers or users) and not has_earlier_users
    if is_further and not found.is_complete:
        # Someone new who logs in can be on the known server as well
        raise UnknownServerError("Emby does not list its users, so its server cannot be recognised. Check EMBY_API_KEY.")
    # One statement, because several requests can meet a new server at the same time
    await db.execute(
        """INSERT OR IGNORE INTO servers (id, emby_id, id_prefix)
           SELECT number, :emby_id, CASE WHEN :is_further THEN printf(:prefix, number) ELSE '' END
           FROM (SELECT MAX(COALESCE(MAX(id), 0) + 1, CASE WHEN :is_further THEN 2 ELSE 1 END) AS number
                 FROM servers)""",
        {"emby_id": emby_id, "is_further": is_further, "prefix": PREFIX_FORMAT},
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
