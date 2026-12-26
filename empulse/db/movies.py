"""Which versions are the same movie. History keeps the item ID that was played."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass

import aiosqlite

from empulse.emby.server import is_same_server
from empulse.play_scope import PlayScope


@dataclass(frozen=True)
class MovieIdentity:
    # What was played, not just the ID: Emby can give an ID to another movie later
    item_id: str
    title: str
    year: int  # 0 if unknown

    movie_key: str
    link_id: str  # the ID Emby has this movie under now, else the one that was played
    # "emby": Emby had it under this title and year. "file": Emby has the same file
    # under another title or year. "title": matched by title and year. "none": another
    # movie has or had this ID.
    source: str
    imdb_key: str = ""
    current: bool = False  # this is what Emby has under item_id, or had when its server last answered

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
    cursor = await db.execute("SELECT * FROM movie_identity")
    rows = [MovieIdentity(**dict(r)) for r in await cursor.fetchall()]
    return {row.pk: row for row in rows}


async def update_identities(
    db: aiosqlite.Connection, changed: list[MovieIdentity], removed: list[tuple[str, str, int]]
) -> None:
    await db.executemany(
        "INSERT OR REPLACE INTO movie_identity "
        "(item_id, title, year, movie_key, link_id, source, imdb_key, current) "
        "VALUES (:item_id, :title, :year, :movie_key, :link_id, :source, :imdb_key, :current)",
        [asdict(row) for row in changed],
    )
    await db.executemany(
        "DELETE FROM movie_identity WHERE item_id = ? AND title = ? AND year = ?", removed
    )
    await db.commit()


async def get_version_ids(db: aiosqlite.Connection, movie_key: str) -> list[str]:
    """The IDs of its versions on every server, as of when that server last answered."""
    rows = await db.execute_fetchall(
        "SELECT item_id FROM movie_identity WHERE movie_key = ? AND current = 1 ORDER BY item_id", [movie_key]
    )
    return [row[0] for row in rows]


async def with_visible_links(db: aiosqlite.Connection, scope: PlayScope, rows: Iterable, link: str) -> list[dict]:
    """The rows, each with an ID in the column *link* that *scope* may see, on the chosen server if there is one.

    link_id is the same for everyone and can lead to another server, such as after an outage. The rows need the
    movie_key, and the ID that was played as played_id: that one is always on the server of the play. It stays
    if nothing fits, also if that server is closed to them, see get_person_scope.
    """
    def fits(item_id: str, played_id: str) -> bool:
        return scope.may_see(item_id) and (scope.server is None or is_same_server(item_id or "", played_id or ""))

    result = [dict(r) for r in rows]
    visible: dict[str, str | None] = {}  # by movie key, because a year can have many plays of one movie
    for row in result:
        if not fits(row[link], row["played_id"]):
            key = row["movie_key"]
            if key not in visible:
                visible[key] = next(
                    (i for i in await get_version_ids(db, key) if fits(i, row["played_id"])), None)
            row[link] = visible[key] or row["played_id"]
    return result


async def find_movie(db: aiosqlite.Connection, scope: PlayScope, item_id: str) -> tuple[str, str]:
    """(movie_key, link_id) of what Emby has under this ID, or else was last played under it."""
    cursor = await db.execute(
        "SELECT movie_key, link_id FROM movie_identity WHERE item_id = ? AND current = 1", [item_id]
    )
    row = await cursor.fetchone()
    if not row:
        cursor = await db.execute(
            f"""SELECT movie_key, link_id FROM movie_identity
               WHERE (item_id, title, year) = (
                   SELECT CASE WHEN item_type = 'Movie' THEN item_id END,
                          COALESCE(item_name, ''), COALESCE(year, 0)
                   FROM history WHERE item_id = ?{scope.sql} ORDER BY started_at DESC, id DESC LIMIT 1
               )""",
            [item_id, *scope.params],
        )
        row = await cursor.fetchone()
    return (row[0], row[1]) if row else (f"item:{item_id}", item_id)
