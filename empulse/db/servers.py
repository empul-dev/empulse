"""The Emby servers this database knows, recognised by the ID Emby gives itself."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import aiosqlite

from empulse.emby.server import PREFIX_FORMAT, KnownServer, ServerUsers, UnknownServerError

logger = logging.getLogger("empulse.servers")

# The first number belongs to the server from before the update, which may not have shown itself yet
NEXT_FURTHER_NUMBER = "MAX(COALESCE(MAX(id), 0) + 1, 2)"


@dataclass(frozen=True)
class OtherServers:
    """What is known about the other servers in the config, by Emby's ID."""

    answered: frozenset[str] = frozenset()
    recognised: frozenset[str] = frozenset()  # those of them that went through recognise()
    is_complete: bool = True  # all of them have answered


GivePrefix = Callable[[str, list[str]], Awaitable[KnownServer]]


async def cannot_give_prefix(emby_id: str, user_ids: list[str]) -> KnownServer:
    raise UnknownServerError("Two earlier Emby servers share unprefixed IDs. Cannot connect both safely.")


async def recognise(
    db: aiosqlite.Connection, emby_id: str, load_users: Callable[[], Awaitable[ServerUsers]],
    *, others: OtherServers = OtherServers(), is_first: bool = True,
    give_prefix: GivePrefix = cannot_give_prefix,
) -> KnownServer:
    """The server with this ID, which is added if it is new.

    Only an unknown server is asked for its users: one with users of a known server is that
    server, which got a new ID, such as by a new installation. Raises UnknownServerError if its
    users do not settle that, because what is decided here stays.

    *give_prefix* changes the recorded IDs of a server whose earlier ones could now be those of
    another connected server, see returning_server.py.
    """
    known = await _find(db, emby_id)
    if not known:
        found = await load_users()
        if not found.ids:
            raise UnknownServerError("Emby sent no users, so its server cannot be recognised")
        known = await _find_by_users(db, emby_id, found, others)
        if not known:
            is_earlier = await _has_unclaimed_users(db, found)
            if is_earlier and await _other_servers_without_prefix(db, emby_id):
                if not found.is_complete:  # the others would stay behind
                    raise UnknownServerError("Emby does not list its users. Check EMBY_API_KEY.")
                return await give_prefix(emby_id, found.ids)
            known = await _add(db, emby_id, found, is_earlier)
    if not known.id_prefix:
        rivals = await _other_servers_without_prefix(db, emby_id)
        # The first server keeps its IDs if it can. A further one changes them even if the other
        # might not come back, because the first would have to change its own when it does.
        if rivals & (others.recognised if is_first else others.answered) or (
            rivals and not is_first and not others.is_complete
        ):
            return await give_prefix(emby_id, [])
    return known


async def _find_by_users(
    db: aiosqlite.Connection, emby_id: str, found: ServerUsers, others: OtherServers
) -> KnownServer | None:
    """The known server that has this ID now, which is stored."""
    # A removed user is no evidence, see _has_unclaimed_users
    users = {(r[0], r[1]) for r in await db.execute_fetchall(
        "SELECT server_id, emby_user_id FROM users WHERE presence <> 'removed'")}
    # A clone can have every user of a server that is still connected.
    matches = []
    for number, old_id, prefix in await db.execute_fetchall("SELECT id, emby_id, id_prefix FROM servers ORDER BY id"):
        server = KnownServer(number, prefix)
        if old_id not in others.answered and any((old_id, server.add_prefix(user_id)) in users for user_id in found.ids):
            matches.append((old_id, server))
    if not matches:
        return None
    if len(matches) > 1:
        raise UnknownServerError("Users match multiple earlier Emby servers. Cannot determine ownership.")
    if not others.is_complete:
        raise UnknownServerError(
            "Its users are those of a known server under another ID. "
            "Whether it is a copy shows once the other Emby servers have answered."
        )
    old_id, server = matches[0]
    await db.execute("UPDATE users SET server_id = ? WHERE server_id = ?", [emby_id, old_id])
    await db.execute("UPDATE servers SET emby_id = ? WHERE id = ?", [emby_id, server.number])
    await db.commit()
    logger.info("Server %s has a new ID in Emby", server.number)
    return server


async def _has_unclaimed_users(db: aiosqlite.Connection, found: ServerUsers) -> bool:
    """Whether it has users from before the ID of their server was stored.

    Those can also be removed users of another server: while only that one was connected, nothing
    showed that they are not from there. A copy has users in common that are not removed as well.
    """
    ids = set(found.ids)
    rows = [r for r in await db.execute_fetchall("SELECT emby_user_id, server_id, presence FROM users") if r[0] in ids]
    return bool(rows) and all(server_id is None or presence == "removed" for _, server_id, presence in rows)


async def _other_servers_without_prefix(db: aiosqlite.Connection, emby_id: str) -> set[str]:
    rows = await db.execute_fetchall("SELECT emby_id FROM servers WHERE id_prefix = '' AND emby_id <> ?", [emby_id])
    return {row[0] for row in rows}


async def _add(db: aiosqlite.Connection, emby_id: str, found: ServerUsers, is_earlier: bool) -> KnownServer:
    """*is_earlier*: it has users from before the ID of their server was stored."""
    [is_known] = await db.execute_fetchall("SELECT EXISTS (SELECT 1 FROM servers) OR EXISTS (SELECT 1 FROM users)")
    is_further = bool(is_known[0]) and not is_earlier
    if is_further and not found.is_complete:
        # Someone new who logs in can be on the known server as well
        raise UnknownServerError("Emby does not list its users, so its server cannot be recognised. Check EMBY_API_KEY.")
    # One statement, because several requests can meet a new server at the same time
    await db.execute(
        f"""INSERT OR IGNORE INTO servers (id, emby_id, id_prefix)
           SELECT number, :emby_id, CASE WHEN :is_further THEN printf(:prefix, number) ELSE '' END
           FROM (SELECT CASE WHEN :is_further THEN {NEXT_FURTHER_NUMBER} ELSE COALESCE(MAX(id), 0) + 1 END AS number
                 FROM servers)""",
        {"emby_id": emby_id, "is_further": is_further, "prefix": PREFIX_FORMAT},
    )
    await db.commit()
    return await _find(db, emby_id)


async def _find(db: aiosqlite.Connection, emby_id: str) -> KnownServer | None:
    cursor = await db.execute("SELECT id, id_prefix FROM servers WHERE emby_id = ?", [emby_id])
    row = await cursor.fetchone()
    return KnownServer(*row) if row else None


async def is_known(db: aiosqlite.Connection, emby_id: str) -> bool:
    return await _find(db, emby_id) is not None


async def get_all(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall("SELECT id, emby_id, name, version, address FROM servers ORDER BY id")
    return [dict(row) for row in rows]


async def save_details(db: aiosqlite.Connection, emby_id: str, name: str, version: str, address: str) -> None:
    await db.execute(
        "UPDATE servers SET name = ?, version = ?, address = ? WHERE emby_id = ?", [name, version, address, emby_id]
    )
    await db.commit()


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
