"""Which Emby item IDs are the same movie. History keeps the ID that was played."""

import aiosqlite


async def get_played_movies(db: aiosqlite.Connection) -> list[dict]:
    """Every movie ID in the history, described by its latest play."""
    cursor = await db.execute(
        """SELECT item_id, item_name, year, runtime_ticks, MAX(started_at)
           FROM history
           WHERE item_type = 'Movie' AND NULLIF(item_id, '') IS NOT NULL
           GROUP BY item_id"""
    )
    return [dict(r) for r in await cursor.fetchall()]


async def get_identities(db: aiosqlite.Connection) -> dict[str, dict]:
    cursor = await db.execute("SELECT item_id, movie_key, link_id, source FROM movie_identity")
    return {r["item_id"]: dict(r) for r in await cursor.fetchall()}


async def save_identities(db: aiosqlite.Connection, identities: list[dict]) -> None:
    await db.executemany(
        """INSERT INTO movie_identity (item_id, movie_key, link_id, source)
           VALUES (:item_id, :movie_key, :link_id, :source)
           ON CONFLICT(item_id) DO UPDATE SET
             movie_key = excluded.movie_key,
             link_id = excluded.link_id,
             source = excluded.source""",
        identities,
    )
    await db.commit()


async def get_movie_key(db: aiosqlite.Connection, item_id: str) -> str:
    """The value of counted_plays.movie_key for this ID, also if it was never played."""
    cursor = await db.execute("SELECT movie_key FROM movie_identity WHERE item_id = ?", [item_id])
    row = await cursor.fetchone()
    return row["movie_key"] if row else f"item:{item_id}"


async def get_link_id(db: aiosqlite.Connection, item_id: str) -> str:
    """The ID under which Emby has this movie now, as far as known."""
    cursor = await db.execute("SELECT link_id FROM movie_identity WHERE item_id = ?", [item_id])
    row = await cursor.fetchone()
    return row["link_id"] if row else item_id
