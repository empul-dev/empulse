"""When each title was last played."""

import aiosqlite

from empulse.db.cached import cached
from empulse.play_scope import PlayScope
from empulse.titles import canonical_name


@cached
async def get_last_plays(db: aiosqlite.Connection, scope: PlayScope) -> list[dict]:
    """By what was played. Every play counts, so this reads the history itself, short plays included."""
    last = "MAX(COALESCE(stopped_at, started_at)) AS played_at"
    movies = await db.execute_fetchall(
        f"""SELECT 'Movie' AS item_type, h.item_id AS item_id, item_name AS name, h.year AS year, m.movie_key, {last}
           FROM history h
           LEFT JOIN movie_identity m ON m.item_id = h.item_id
                AND m.title = COALESCE(h.item_name, '') AND m.year = COALESCE(h.year, 0)
           WHERE item_type = 'Movie'{scope.sql}
           GROUP BY h.item_id, item_name, h.year""",
        scope.params,
    )
    # The year of an episode is not that of its series
    series = await db.execute_fetchall(
        f"""SELECT 'Series' AS item_type, series_id AS item_id, series_name AS name, NULL AS year,
                  NULL AS movie_key, {last}
           FROM current_history
           WHERE item_type = 'Episode'{scope.sql}
           GROUP BY series_id, series_name""",
        scope.params,
    )
    return [dict(row) | {"canonical": canonical_name(row["name"])} for row in (*movies, *series)]


@cached
async def get_movie_keys(db: aiosqlite.Connection) -> dict[str, str]:
    """The movie key of every version that Emby has, by item ID."""
    rows = await db.execute_fetchall("SELECT item_id, movie_key FROM movie_identity WHERE current = 1")
    return dict(tuple(row) for row in rows)
