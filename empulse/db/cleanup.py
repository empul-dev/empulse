"""When each title was last played."""

from datetime import datetime, timezone

import aiosqlite

from empulse.cleanup import Play
from empulse.db.cached import cached
from empulse.play_scope import PlayScope
from empulse.titles import canonical_name


def _parse(played_at: str) -> datetime:
    date = datetime.fromisoformat(played_at)
    return date if date.tzinfo else date.replace(tzinfo=timezone.utc)


@cached
async def get_last_plays(db: aiosqlite.Connection, scope: PlayScope) -> list[Play]:
    """By what was played. Every play counts, so this reads the history itself, short plays included."""
    last = "MAX(COALESCE(stopped_at, started_at)) AS played_at"
    movies = await db.execute_fetchall(
        f"""SELECT h.item_id AS item_id, item_name, h.year AS year, m.movie_key, {last}
           FROM history h
           LEFT JOIN movie_identity m ON m.item_id = h.item_id
                AND m.title = COALESCE(h.item_name, '') AND m.year = COALESCE(h.year, 0)
           WHERE item_type = 'Movie'{scope.sql}
           GROUP BY h.item_id, item_name, h.year""",
        scope.params,
    )
    series = await db.execute_fetchall(
        f"""SELECT series_id, series_name, {last}
           FROM current_history
           WHERE item_type = 'Episode'{scope.sql}
           GROUP BY series_id, series_name""",
        scope.params,
    )
    return [
        Play("Movie", row["item_id"], canonical_name(row["item_name"]), row["year"], _parse(row["played_at"]),
             row["movie_key"])
        for row in movies
    ] + [
        Play("Series", row["series_id"], canonical_name(row["series_name"]), None, _parse(row["played_at"]))
        for row in series
    ]


@cached
async def get_movie_keys(db: aiosqlite.Connection) -> dict[str, str]:
    """The movie key of every version that Emby has, by item ID."""
    rows = await db.execute_fetchall("SELECT item_id, movie_key FROM movie_identity WHERE current = 1")
    return dict(tuple(row) for row in rows)
