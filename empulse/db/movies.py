"""Which versions are the same movie. History keeps the item ID that was played."""

from dataclasses import astuple, dataclass

import aiosqlite

from empulse.database import MOVIE_IDENTITY_JOIN


@dataclass(frozen=True)
class MovieIdentity:
    # What was played, not just the ID: Emby can give an ID to another movie later
    item_id: str
    title: str
    year: int  # 0 if unknown

    movie_key: str
    link_id: str  # the ID Emby has this movie under now
    source: str  # "emby" (by ID), "title" (by title and year) or "none"
    imdb_key: str = ""
    current: bool = False  # this is what Emby has under item_id now

    @property
    def pk(self) -> tuple[str, str, int]:
        return self.item_id, self.title, self.year


async def get_played_movies(db: aiosqlite.Connection) -> list[dict]:
    """Every item ID, title and year in the history, with the latest runtime."""
    cursor = await db.execute(
        """SELECT item_id, item_name, year, runtime_ticks, MAX(started_at)
           FROM history
           WHERE item_type = 'Movie' AND NULLIF(item_id, '') IS NOT NULL
           GROUP BY item_id, item_name, year"""
    )
    return [dict(r) for r in await cursor.fetchall()]


async def get_identities(db: aiosqlite.Connection) -> dict[tuple[str, str, int], MovieIdentity]:
    cursor = await db.execute(
        "SELECT item_id, title, year, movie_key, link_id, source, imdb_key, current FROM movie_identity"
    )
    rows = [MovieIdentity(*r[:7], current=bool(r[7])) for r in await cursor.fetchall()]
    return {row.pk: row for row in rows}


async def update_identities(
    db: aiosqlite.Connection, changed: list[MovieIdentity], removed: list[tuple[str, str, int]]
) -> None:
    await db.executemany(
        "INSERT OR REPLACE INTO movie_identity "
        "(item_id, title, year, movie_key, link_id, source, imdb_key, current) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [astuple(row) for row in changed],
    )
    await db.executemany(
        "DELETE FROM movie_identity WHERE item_id = ? AND title = ? AND year = ?", removed
    )
    await db.commit()


async def find_movie(db: aiosqlite.Connection, item_id: str) -> tuple[str, str]:
    """(movie_key, link_id) of what Emby has under this ID, or else was last played under it."""
    cursor = await db.execute(
        "SELECT movie_key, link_id FROM movie_identity WHERE item_id = ? AND current = 1", [item_id]
    )
    row = await cursor.fetchone()
    if not row:
        cursor = await db.execute(
            f"""SELECT COALESCE(m.movie_key, 'item:' || h.item_id), COALESCE(m.link_id, h.item_id)
                FROM history h {MOVIE_IDENTITY_JOIN}
                WHERE h.item_id = ? ORDER BY h.started_at DESC LIMIT 1""",
            [item_id],
        )
        row = await cursor.fetchone()
    return (row[0], row[1]) if row else (f"item:{item_id}", item_id)
