import aiosqlite

from empulse.db.servers import get_numbers_of_users
from empulse.emby.server import is_same_server
from empulse.play_scope import PlayScope


async def upsert_library(db: aiosqlite.Connection, data: dict):
    data = {"child_count": None, "server_id": None, **data}
    await db.execute(
        """INSERT INTO libraries (emby_library_id, name, library_type, item_count, child_count, server_id)
           VALUES (:emby_library_id, :name, :library_type, :item_count, :child_count, :server_id)
           ON CONFLICT(emby_library_id) DO UPDATE SET
             name = excluded.name,
             library_type = excluded.library_type,
             item_count = excluded.item_count,
             child_count = excluded.child_count,
             server_id = excluded.server_id""",
        data,
    )
    await db.commit()


async def delete_missing_libraries(db: aiosqlite.Connection, server_number: int | None, found: list[str]) -> None:
    """Forget those that a server no longer has, given all it has now, at least one.

    One without a server is from before it was stored. The prefix tells whether it can be from this one."""
    rows = await db.execute_fetchall(
        "SELECT emby_library_id FROM libraries WHERE server_id IS NULL OR server_id = ?", [server_number])
    gone = [(i,) for (i,) in rows if i not in found and is_same_server(i, found[0])]
    await db.executemany("DELETE FROM libraries WHERE emby_library_id = ?", gone)
    await db.commit()


async def get_all_libraries(db: aiosqlite.Connection, scope: PlayScope) -> list[dict]:
    """Those on the servers someone may see, or on the chosen one."""
    # Their number too, because servers from before the update can share IDs without a prefix
    cursor = await db.execute(
        """SELECT * FROM libraries WHERE ? IS NULL OR server_id = ?
           ORDER BY name, emby_library_id""",
        [scope.server, scope.server],
    )
    rows = await cursor.fetchall()
    if scope.is_everyone:
        return [dict(r) for r in rows]
    numbers = await get_numbers_of_users(db, scope.present_ids)
    return [dict(r) for r in rows if any(
        is_same_server(r["emby_library_id"], user_id) and (r["server_id"] is None or number in (None, r["server_id"]))
        for user_id, number in numbers.items()
    )]


async def upsert_server_info(db: aiosqlite.Connection, data: dict):
    await db.execute(
        """INSERT INTO server_info (id, server_name, version, local_address, wan_address, os)
           VALUES (1, :server_name, :version, :local_address, :wan_address, :os)
           ON CONFLICT(id) DO UPDATE SET
             server_name = excluded.server_name,
             version = excluded.version,
             local_address = excluded.local_address,
             wan_address = excluded.wan_address,
             os = excluded.os""",
        data,
    )
    await db.commit()


async def get_server_info(db: aiosqlite.Connection) -> dict | None:
    cursor = await db.execute("SELECT * FROM server_info WHERE id = 1")
    row = await cursor.fetchone()
    return dict(row) if row else None
