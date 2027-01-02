import json
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, timezone

import aiosqlite

from empulse.db.cached import cached
from empulse.db.movies import find_movie, with_visible_links
from empulse.db.persons import get_person_scope, with_person_names
from empulse.formatting import english_transcode_reason, video_format
from empulse.period import Period, _local, _zone
from empulse.play_scope import PlayScope
from empulse.stream_kind import IS_TRANSCODE_SQL, NO_REASON, REASONS_SQL


def _safe_order(metric: str) -> str:
    """Return a safe ORDER BY column name for metric queries."""
    return "plays" if metric == "plays" else "total_duration"


# The views compute these names, which no index can serve. The IN lists are the plays that can
# match at all; the comparison after them decides.


def _in_series(name: str) -> tuple[str, list[str]]:
    """Condition on counted_plays, with its parameters, for the plays of a series by current name."""
    return """id IN (SELECT id FROM history WHERE series_name = ?
                  UNION SELECT id FROM history WHERE series_name IN
                      (SELECT series_name FROM series_identity WHERE current_name = ?))
           AND series_name = ?""", [name] * 3


def _in_movie(movie_key: str) -> tuple[str, list[str]]:
    """The same for a movie in all its versions. A key of "item:" and an ID is that of an unidentified one."""
    return """id IN (SELECT id FROM history WHERE item_id = substr(?, 6)
                 UNION SELECT id FROM history WHERE item_id IN
                     (SELECT item_id FROM movie_identity WHERE movie_key = ?))
          AND movie_key = ?""", [movie_key] * 3


# A started_at upper bound later than any stored timestamp.
_OPEN_END = "9999"


async def _totals_by_window(
    db: aiosqlite.Connection,
    scope: PlayScope,
    source: str,
    where: str,
    params: list,
    tz: str,
    labels: tuple[str, ...],
    select: str,
) -> dict:
    """Totals for rows of *source* that match *where*, per fixed window label.

    last_24h is a rolling 24 hours; last_7d/last_30d are Periods; all_time is unbounded.
    *source*, *where* and *select* are trusted SQL from this module, never user input.
    """
    now = datetime.now(timezone.utc)
    windows = {
        "last_24h": (
            (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S"),
            _OPEN_END,
        ),
        "last_7d": Period.last(7, tz, now).bounds,
        "last_30d": Period.last(30, tz, now).bounds,
        "all_time": ("", _OPEN_END),
    }
    result = {}
    for label in labels:
        cursor = await db.execute(
            f"SELECT {select} FROM {source} WHERE {where} AND started_at >= ? AND started_at < ?{scope.sql}",
            [*params, *windows[label], *scope.params],
        )
        result[label] = dict(await cursor.fetchone())
    return result


async def get_total_plays(db: aiosqlite.Connection, scope: PlayScope) -> int:
    cursor = await db.execute(f"SELECT COUNT(*) FROM recorded_plays WHERE TRUE{scope.sql}", scope.params)
    row = await cursor.fetchone()
    return row[0]


async def get_total_duration(db: aiosqlite.Connection, scope: PlayScope) -> int:
    cursor = await db.execute(
        f"SELECT COALESCE(SUM(duration_seconds), 0) FROM recorded_plays WHERE TRUE{scope.sql}", scope.params
    )
    row = await cursor.fetchone()
    return row[0]


@cached
async def get_top_users(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5, metric: str = "plays"
) -> list[dict]:
    order = _safe_order(metric)
    cursor = await db.execute(
        f"""SELECT person as user_id, user_name, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY person
           ORDER BY {order} DESC, user_id LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return await with_person_names(db, [dict(r) for r in rows])


# Movie queries group by movie_key. SQLite takes the other columns from the row with
# the single MAX(), so a movie is shown as it was last played.


@cached
async def get_most_watched_movies(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5, metric: str = "plays"
) -> list[dict]:
    order = _safe_order(metric)
    cursor = await db.execute(
        f"""SELECT link_id as item_id, movie_key, item_id as played_id, item_name, year, COUNT(*) as plays,
                  COUNT(DISTINCT person) as users,
                  SUM(duration_seconds) as total_duration,
                  MAX(started_at) as last_play
           FROM counted_plays
           WHERE item_type = 'Movie' AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY movie_key
           ORDER BY {order} DESC, movie_key LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    return await with_visible_links(db, scope, await cursor.fetchall(), "item_id")


@cached
async def get_most_popular_movies(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT link_id as item_id, movie_key, item_id as played_id, item_name, year, COUNT(DISTINCT person) as users,
                  COUNT(*) as plays,
                  MAX(started_at) as last_play
           FROM counted_plays
           WHERE item_type = 'Movie' AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY movie_key
           ORDER BY users DESC, plays DESC, movie_key LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    return await with_visible_links(db, scope, await cursor.fetchall(), "item_id")


async def with_series_posters(
    db: aiosqlite.Connection, scope: PlayScope, rows, name: str, plays: PlayScope | None = None
) -> list[dict]:
    """The rows, each with the series ID of its latest play as the poster, or that of an episode if there is none.
    Those they may open come first.

    *plays* are those of one person, if *scope* only says what whoever looks at it may open.
    Looked up here for the few rows shown, because a subquery would run for every series.
    """
    plays = plays or scope
    result = [dict(r) for r in rows]
    for row in result:
        if not row[name]:
            continue  # a movie, or an episode without a series
        where, params = _in_series(row[name])
        # The + keeps SQLite from walking every episode through the item_type index
        cursor = await db.execute(
            f"""SELECT COALESCE(NULLIF(series_id, ''), item_id) as poster_id FROM counted_plays
                WHERE {where} AND +item_type = 'Episode'{plays.sql}
                GROUP BY 1 ORDER BY MAX(NULLIF(series_id, '') IS NOT NULL) DESC, MAX(started_at) DESC, poster_id""",
            [*params, *plays.params],
        )
        if found := [r[0] for r in await cursor.fetchall()]:
            row["poster_id"] = next(filter(scope.may_see, found), found[0])
    return result


@cached
async def get_most_watched_shows(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5, metric: str = "plays"
) -> list[dict]:
    order = _safe_order(metric)
    cursor = await db.execute(
        f"""SELECT h.series_name, COUNT(*) as plays,
                  COUNT(DISTINCT person) as users,
                  SUM(duration_seconds) as total_duration,
                  MIN(h.item_id) as poster_id
           FROM counted_plays h
           WHERE h.item_type = 'Episode' AND h.series_name IS NOT NULL
                 AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY h.series_name
           ORDER BY {order} DESC, h.series_name LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return await with_series_posters(db, scope, rows, "series_name")


@cached
async def get_most_popular_shows(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT h.series_name, COUNT(DISTINCT person) as users,
                  COUNT(*) as plays,
                  MIN(h.item_id) as poster_id
           FROM counted_plays h
           WHERE h.item_type = 'Episode' AND h.series_name IS NOT NULL
                 AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY h.series_name
           ORDER BY users DESC, plays DESC, h.series_name LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return await with_series_posters(db, scope, rows, "series_name")


@cached
async def get_recently_watched(db: aiosqlite.Connection, scope: PlayScope, limit: int = 5) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT link_id as item_id, movie_key, item_id as played_id, item_name, series_name, series_id, season_number, episode_number,
                  item_type, year, user_name, started_at, server_id
           FROM counted_plays WHERE TRUE{scope.sql}
           ORDER BY started_at DESC, id DESC LIMIT ?""",
        [*scope.params, limit],
    )
    return await with_visible_links(db, scope, await cursor.fetchall(), "item_id")


@cached
async def get_watched_series_keys(db: aiosqlite.Connection, scope: PlayScope) -> dict[str, set[str]]:
    """Return known watched series identifiers from local playback history."""
    cursor = await db.execute(
        f"""SELECT DISTINCT NULLIF(TRIM(series_id), '') as series_id,
                  NULLIF(TRIM(series_name), '') as series_name
           FROM current_history
           WHERE item_type = 'Episode'
             AND (NULLIF(TRIM(series_id), '') IS NOT NULL
                  OR NULLIF(TRIM(series_name), '') IS NOT NULL){scope.sql}""",
        scope.params,
    )
    rows = await cursor.fetchall()
    series_ids = {row["series_id"] for row in rows if row["series_id"]}
    series_names = {row["series_name"] for row in rows if row["series_name"]}
    return {"series_ids": series_ids, "series_names": series_names}


@cached
async def get_watched_item_keys(
    db: aiosqlite.Connection, scope: PlayScope, item_type: str
) -> dict[str, set]:
    """Return watched identifiers for a given history item type."""
    if item_type == "Episode":
        return await get_watched_series_keys(db, scope)

    cursor = await db.execute(
        f"""SELECT DISTINCT NULLIF(TRIM(item_id), '') as item_id,
                  NULLIF(TRIM(item_name), '') as item_name, year
           FROM history
           WHERE item_type = ?
             AND (NULLIF(TRIM(item_id), '') IS NOT NULL
                  OR NULLIF(TRIM(item_name), '') IS NOT NULL){scope.sql}""",
        [item_type, *scope.params],
    )
    rows = await cursor.fetchall()
    item_ids = {row["item_id"] for row in rows if row["item_id"]}
    item_names = {row["item_name"] for row in rows if row["item_name"]}
    # The other versions too, which can be on another server. Not from counted_plays, which has their
    # movie_key already: a movie someone stopped after a few minutes does not count as unwatched either.
    if item_type == "Movie":
        item_ids |= {row[0] for row in await db.execute_fetchall(
            f"""SELECT item_id FROM movie_identity WHERE current = 1 AND movie_key IN (
                   SELECT m.movie_key FROM history h JOIN movie_identity m ON m.item_id = h.item_id
                        AND m.title = COALESCE(h.item_name, '') AND m.year = COALESCE(h.year, 0)
                   WHERE h.item_type = 'Movie'{scope.sql})""",
            scope.params,
        )}
    return {
        "series_ids": item_ids,
        "series_names": item_names,
        "names_with_year": {(row["item_name"], row["year"]) for row in rows if row["item_name"] and row["year"]},
        "names_without_year": {row["item_name"] for row in rows if row["item_name"] and not row["year"]},
    }


@cached
async def get_most_active_platforms(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5, metric: str = "plays"
) -> list[dict]:
    order = _safe_order(metric)
    cursor = await db.execute(
        f"""SELECT client, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY client
           ORDER BY {order} DESC, client LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


@cached
async def get_most_active_libraries(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 5, metric: str = "plays"
) -> list[dict]:
    order = _safe_order(metric)
    cursor = await db.execute(
        f"""SELECT item_type, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY item_type
           ORDER BY {order} DESC, item_type LIMIT ?""",
        [*period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_plays_per_day(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY date
           ORDER BY date""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days([dict(r) for r in rows], plays=0, total_duration=0)


async def get_plays_by_type(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT item_type, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY item_type ORDER BY plays DESC""",
        [*period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


@cached
async def get_user_stats(db: aiosqlite.Connection, user_id: str) -> dict:
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""SELECT COUNT(*) as total_plays,
                  COALESCE(SUM(duration_seconds), 0) as total_duration,
                  (SELECT MAX(started_at) FROM history WHERE TRUE{person_scope.sql}) as last_play
           FROM recorded_plays WHERE TRUE{person_scope.sql}""",
        person_scope.params * 2,
    )
    row = await cursor.fetchone()
    return dict(row)


async def get_item_stats(
    db: aiosqlite.Connection, scope: PlayScope, item_id: str, tz: str = "UTC"
) -> dict:
    """Get play stats for a specific item, in all versions of a movie, across time periods."""
    return await _totals_by_window(
        db,
        scope,
        "counted_plays",
        *_in_movie((await find_movie(db, scope, item_id))[0]),
        tz,
        ("last_24h", "last_7d", "last_30d", "all_time"),
        "COUNT(*) as plays, COALESCE(SUM(duration_seconds), 0) as duration",
    )


@cached
async def get_item_user_stats(db: aiosqlite.Connection, scope: PlayScope, item_id: str) -> list[dict]:
    """Get per-user play stats for an item, in all versions of a movie."""
    where, params = _in_movie((await find_movie(db, scope, item_id))[0])
    cursor = await db.execute(
        f"""SELECT person as user_id, user_name, COUNT(*) as plays,
                  COALESCE(SUM(duration_seconds), 0) as total_duration
           FROM counted_plays WHERE {where}{scope.sql}
           GROUP BY person ORDER BY plays DESC, user_id""",
        [*params, *scope.params],
    )
    rows = await cursor.fetchall()
    return await with_person_names(db, [dict(r) for r in rows])


async def get_series_stats(
    db: aiosqlite.Connection, scope: PlayScope, series_name: str, tz: str = "UTC"
) -> dict:
    """Get play stats for a series across time periods."""
    return await _totals_by_window(
        db,
        scope,
        "counted_plays",
        *_in_series(series_name),
        tz,
        ("last_24h", "last_7d", "last_30d", "all_time"),
        "COUNT(*) as plays, COALESCE(SUM(duration_seconds), 0) as duration",
    )


@cached
async def get_series_user_stats(
    db: aiosqlite.Connection, scope: PlayScope, series_name: str
) -> list[dict]:
    """Get per-user play stats for a series."""
    where, params = _in_series(series_name)
    cursor = await db.execute(
        f"""SELECT person as user_id, user_name, COUNT(*) as plays,
                  COALESCE(SUM(duration_seconds), 0) as total_duration
           FROM counted_plays WHERE {where}{scope.sql}
           GROUP BY person ORDER BY plays DESC, user_id""",
        [*params, *scope.params],
    )
    rows = await cursor.fetchall()
    return await with_person_names(db, [dict(r) for r in rows])


@cached
async def get_user_plays_per_day(
    db: aiosqlite.Connection, user_id: str, period: Period
) -> list[dict]:
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{person_scope.sql}
           GROUP BY date
           ORDER BY date""",
        [period.tz, *period.bounds, *person_scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days([dict(r) for r in rows], plays=0, total_duration=0)


@cached
async def get_user_plays_by_type(
    db: aiosqlite.Connection, user_id: str, period: Period
) -> list[dict]:
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""SELECT item_type, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{person_scope.sql}
           GROUP BY item_type ORDER BY plays DESC""",
        [*period.bounds, *person_scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


@cached
async def get_user_most_watched(
    db: aiosqlite.Connection, scope: PlayScope, user_id: str, period: Period, limit: int = 10
) -> list[dict]:
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""SELECT
               COALESCE(h.series_name, h.item_name) as title, h.series_name,
               COALESCE(NULLIF(h.series_id, ''), h.link_id) as poster_id,
               h.movie_key, h.item_id as played_id,
               COUNT(*) as plays,
               SUM(duration_seconds) as total_duration,
               MAX(started_at) as last_play
           FROM counted_plays h
           WHERE h.started_at >= ? AND started_at < ?{person_scope.sql}
           GROUP BY h.series_name, CASE WHEN h.item_type = 'Movie' THEN h.movie_key
                                        WHEN h.series_name IS NULL THEN h.item_name END
           ORDER BY plays DESC, title, movie_key LIMIT ?""",
        [*period.bounds, *person_scope.params, limit],
    )
    rows = await with_visible_links(db, scope, await cursor.fetchall(), "poster_id")
    return await with_series_posters(db, scope, rows, "series_name", person_scope)


@cached
async def get_library_stats(
    db: aiosqlite.Connection, scope: PlayScope, item_type: str, tz: str = "UTC"
) -> dict:
    return await _totals_by_window(
        db,
        scope,
        "recorded_plays",
        "item_type = ?",
        [item_type],
        tz,
        ("last_7d", "last_30d", "all_time"),
        "COUNT(*) as plays, COALESCE(SUM(duration_seconds), 0) as duration, "
        "COUNT(DISTINCT person) as users",
    )


@cached
async def get_library_top_items(
    db: aiosqlite.Connection, scope: PlayScope, item_type: str, period: Period, limit: int = 10
) -> list[dict]:
    if item_type == "Episode":
        cursor = await db.execute(
            f"""SELECT COALESCE(h.series_name, h.item_name) as title, h.series_name,
                      MIN(h.item_id) as poster_id,
                      COUNT(*) as plays,
                      SUM(duration_seconds) as total_duration,
                      COUNT(DISTINCT person) as users
               FROM counted_plays h
               WHERE h.item_type = ? AND h.started_at >= ? AND started_at < ?{scope.sql}
               GROUP BY h.series_name, CASE WHEN h.series_name IS NULL THEN h.item_name END
               ORDER BY plays DESC, title, h.series_name LIMIT ?""",
            [item_type, *period.bounds, *scope.params, limit],
        )
        return await with_series_posters(db, scope, await cursor.fetchall(), "series_name")
    else:
        cursor = await db.execute(
            f"""SELECT item_name as title, link_id as poster_id, movie_key, item_id as played_id,
                      COUNT(*) as plays,
                      SUM(duration_seconds) as total_duration,
                      COUNT(DISTINCT person) as users,
                      MAX(started_at) as last_play
               FROM counted_plays
               WHERE item_type = ? AND started_at >= ? AND started_at < ?{scope.sql}
               GROUP BY movie_key
               ORDER BY plays DESC, movie_key LIMIT ?""",
            [item_type, *period.bounds, *scope.params, limit],
        )
    return await with_visible_links(db, scope, await cursor.fetchall(), "poster_id")


@cached
async def get_library_top_users(
    db: aiosqlite.Connection, scope: PlayScope, item_type: str, period: Period, limit: int = 10
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT person as user_id, user_name, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE item_type = ? AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY person
           ORDER BY plays DESC, user_id LIMIT ?""",
        [item_type, *period.bounds, *scope.params, limit],
    )
    rows = await cursor.fetchall()
    return await with_person_names(db, [dict(r) for r in rows])


async def get_library_plays_per_day(
    db: aiosqlite.Connection, scope: PlayScope, item_type: str, period: Period
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date, COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE item_type = ? AND started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY date
           ORDER BY date""",
        [period.tz, item_type, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days([dict(r) for r in rows], plays=0, total_duration=0)


async def get_plays_by_day_of_week(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_dow(started_at, ?) as dow,
                  COUNT(*) as plays, SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY dow ORDER BY dow""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_plays_by_hour(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_hour(started_at, ?) as hour,
                  COUNT(*) as plays, SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY hour ORDER BY hour""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_plays_per_month(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_month(started_at, ?) as month,
                  COUNT(*) as plays, COALESCE(SUM(duration_seconds), 0) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY month ORDER BY month""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_plays_by_date_stacked(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date, item_type,
                  COUNT(*) as plays, SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY date, item_type
           ORDER BY date""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days(
        [dict(r) for r in rows], by="item_type", plays=0, total_duration=0
    )


async def _names_for_admins(db: aiosqlite.Connection, scope: PlayScope, rows: Iterable[aiosqlite.Row]) -> dict | None:
    """The name of each person in the rows. None for everyone else, who only sees plays of their own."""
    if not scope.is_everyone:
        return None
    people = {r["person"]: {"user_id": r["person"], "user_name": r["user_name"]} for r in rows}
    return {person["user_id"]: person["user_name"] for person in await with_person_names(db, list(people.values()))}


def _most_plays_first(devices: dict[tuple, int], names: dict | None) -> list[dict]:
    """The plays of each (device, app, person), as the charts list them."""
    ranked = sorted(devices.items(), key=lambda entry: (-entry[1], *(value or "" for value in entry[0])))
    return [
        {"name": name, "client": client, "plays": plays, **({} if names is None else {"user": names[person]})}
        for (name, client, person), plays in ranked
    ]


async def get_plays_by_stream_type(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    """Plays per day and stream kind, on which devices they were and, for admins, whose."""
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date, stream_kind, device_name, client, person, user_name,
                  COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY date, stream_kind, device_name, client, person
           ORDER BY date""",
        [period.tz, *period.bounds, *scope.params],
    )
    plays = await cursor.fetchall()
    names = await _names_for_admins(db, scope, plays)
    found: dict[tuple, dict[tuple, int]] = {}
    for r in plays:
        found.setdefault((r["date"], r["stream_kind"]), {})[r["device_name"], r["client"], r["person"]] = r["plays"]
    rows = [
        {"date": date, "stream_kind": kind, "plays": sum(devices.values()), "devices": _most_plays_first(devices, names)}
        for (date, kind), devices in found.items()
    ]
    return period.fill_days(rows, by="stream_kind", plays=0, devices=[])


async def get_source_resolution_distribution(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT json_extract(stream_info, '$.video.width') AS width,
                  json_extract(stream_info, '$.video.height') AS height,
                  COUNT(*) AS plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY width, height""",
        [*period.bounds, *scope.params],
    )
    plays: Counter[str] = Counter()
    for width, height, count in await cursor.fetchall():
        if not height:
            resolution = "Unknown"
        else:
            resolution = video_format(width, height) or ("480p" if height >= 480 else "Other")
        plays[resolution] += count
    return [
        {"resolution": resolution, "plays": count}
        for resolution, count in sorted(plays.items(), key=lambda entry: (-entry[1], entry[0]))
    ]


async def get_transcode_ratio(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT stream_kind, COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql} AND play_method IS NOT NULL
           GROUP BY stream_kind ORDER BY plays DESC, stream_kind""",
        [*period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_transcode_reasons_by_client(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, clients: int = 8, reasons: int = 6
) -> dict:
    """Transcoded plays per client split by Emby TranscodeReasons, for a
    stacked bar. A play with several reasons counts once per reason; plays
    with none stored (pre-0.2.8 rows, or Emby gave none) count as "Unknown".
    Reasons beyond the top ``reasons`` overall collapse into "Other", where a
    play counts once. The names of the reasons stay English. ``devices`` has
    the devices of each segment and, for admins, whose plays they were,
    ``codes`` what Emby calls each reason."""
    cursor = await db.execute(
        f"""WITH t AS MATERIALIZED (
               SELECT client, device_name, person, user_name, {REASONS_SQL} AS reasons
               FROM recorded_plays
               WHERE started_at >= ? AND started_at < ?{scope.sql} AND {IS_TRANSCODE_SQL} AND client IS NOT NULL
           ), top AS (
               SELECT client, COUNT(*) AS n FROM t
               GROUP BY client ORDER BY n DESC, client LIMIT ?
           )
           SELECT t.client, t.device_name, t.person, t.user_name, t.reasons, COUNT(*) AS plays
           FROM t JOIN top USING (client)
           GROUP BY t.client, t.device_name, t.person, t.reasons
           ORDER BY MAX(top.n) DESC, t.client""",
        [*period.bounds, *scope.params, clients],
    )
    rows = await cursor.fetchall()

    codes: dict[str, set[str]] = {}  # of Emby, two can have the same label
    labels_of: dict[str | None, set[str]] = {}  # by the recorded reasons
    for recorded in {r["reasons"] for r in rows}:
        labels_of[recorded] = set()
        for code in [code for code in json.loads(recorded or "[]") or [] if code] or [NO_REASON]:
            label = english_transcode_reason(code)
            codes.setdefault(label, set()).add(code)
            labels_of[recorded].add(label)

    totals: Counter[str] = Counter()
    for r in rows:
        totals.update(dict.fromkeys(labels_of[r["reasons"]], r["plays"]))
    # ponytail: "Unknown" is kept as its own bucket, never folded into "Other".
    ranked = sorted((k for k in totals if k != NO_REASON), key=lambda k: (-totals[k], k))
    rare = set(ranked[reasons:])
    labels = ranked[:reasons]
    if rare:
        codes["Other"] = set().union(*(codes[k] for k in rare))
        labels.append("Other")
    if NO_REASON in totals:
        labels.append(NO_REASON)

    client_names = list(dict.fromkeys(r["client"] for r in rows))
    devices: dict[tuple, Counter[tuple]] = {}  # by reason and app, then by (device, app, person)
    for r in rows:
        for label in {"Other" if k in rare else k for k in labels_of[r["reasons"]]}:
            segment = devices.setdefault((label, r["client"]), Counter())
            segment[r["device_name"], r["client"], r["person"]] += r["plays"]
    names = await _names_for_admins(db, scope, rows)
    return {
        "clients": client_names,
        "reasons": labels,
        "counts": {k: [sum(devices.get((k, c), {}).values()) for c in client_names] for k in labels},
        "codes": {k: sorted(codes[k]) for k in labels},
        "devices": {k: [_most_plays_first(devices.get((k, c), {}), names) for c in client_names] for k in labels},
    }


async def get_top_platforms_with_stream_type(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 10
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT client, stream_kind, COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql} AND client IS NOT NULL
           GROUP BY client, stream_kind
           ORDER BY plays DESC, client, stream_kind""",
        [*period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_top_users_with_stream_type(
    db: aiosqlite.Connection, scope: PlayScope, period: Period, limit: int = 10
) -> list[dict]:
    cursor = await db.execute(
        f"""SELECT person as user_id, user_name, stream_kind, COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY person, stream_kind
           ORDER BY plays DESC, user_id, stream_kind""",
        [*period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return await with_person_names(db, [dict(r) for r in rows])


async def get_completion_breakdown(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    """Breakdown of plays by completion percentage range. It is unknown for some imported plays."""
    cursor = await db.execute(
        f"""SELECT
               CASE
                   WHEN percent_complete >= 75 THEN '75-100%'
                   WHEN percent_complete >= 50 THEN '50-75%'
                   WHEN percent_complete >= 25 THEN '25-50%'
                   ELSE '0-25%'
               END as range,
               COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ? AND percent_complete IS NOT NULL{scope.sql}
           GROUP BY range
           ORDER BY
               CASE range
                   WHEN '0-25%' THEN 1
                   WHEN '25-50%' THEN 2
                   WHEN '50-75%' THEN 3
                   WHEN '75-100%' THEN 4
               END""",
        [*period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_period_comparison(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> dict:
    """Stats for the period and its previous period."""
    cursor = await db.execute(
        f"""SELECT COUNT(*) as plays,
                  COALESCE(SUM(duration_seconds), 0) as total_duration,
                  COUNT(DISTINCT person) as unique_users,
                  COUNT(DISTINCT movie_key) as unique_items
           FROM counted_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}""",
        [*period.bounds, *scope.params],
    )
    current = dict(await cursor.fetchone())

    cursor = await db.execute(
        f"""SELECT COUNT(*) as plays,
                  COALESCE(SUM(duration_seconds), 0) as total_duration,
                  COUNT(DISTINCT person) as unique_users,
                  COUNT(DISTINCT movie_key) as unique_items
           FROM counted_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}""",
        [*period.previous().bounds, *scope.params],
    )
    previous = dict(await cursor.fetchone())
    return {"current": current, "previous": previous}


async def get_bandwidth_stats(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    """Average bitrate per day from stream_info JSON."""
    cursor = await db.execute(
        f"""SELECT local_date(started_at, ?) as date,
                  AVG(json_extract(stream_info, '$.media.bitrate')) as avg_bitrate,
                  COUNT(*) as plays
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
                 AND json_extract(stream_info, '$.media.bitrate') IS NOT NULL
                 AND json_extract(stream_info, '$.media.bitrate') > 0
           GROUP BY date
           ORDER BY date""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days([dict(r) for r in rows], avg_bitrate=None, plays=0)


async def get_plays_by_location(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    """Plays per day by client network (LAN/remote/unknown) plus avg remote bitrate."""
    cursor = await db.execute(
        f"""SELECT date,
                  SUM(scope = 'lan') as lan,
                  SUM(scope = 'remote') as remote,
                  SUM(scope = 'unknown') as unknown,
                  AVG(CASE WHEN scope = 'remote' AND bitrate > 0 THEN bitrate END)
                      as remote_avg_bitrate
           FROM (SELECT local_date(started_at, ?) as date,
                        ip_scope(ip_address) as scope,
                        json_extract(stream_info, '$.media.bitrate') as bitrate
                 FROM recorded_plays
                 WHERE started_at >= ? AND started_at < ?{scope.sql})
           GROUP BY date
           ORDER BY date""",
        [period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return period.fill_days(
        [dict(r) for r in rows], lan=0, remote=0, unknown=0, remote_avg_bitrate=None
    )


async def get_watch_heatmap(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> list[dict]:
    """Play counts grouped by day-of-week and hour for heatmap rendering."""
    cursor = await db.execute(
        f"""SELECT local_dow(started_at, ?) as dow,
                  local_hour(started_at, ?) as hour,
                  COUNT(*) as plays,
                  SUM(duration_seconds) as total_duration
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql}
           GROUP BY dow, hour
           ORDER BY dow, hour""",
        [period.tz, period.tz, *period.bounds, *scope.params],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def get_concurrent_streams(
    db: aiosqlite.Connection, scope: PlayScope, period: Period
) -> list[dict]:
    """Peak simultaneous streams per local day, and how many of those were video transcodes.

    Sweep line over start/stop events; a stream spanning midnight counts toward each
    local day it overlaps. A stop at the same instant as a start is not concurrent.
    """
    start, end = period.bounds
    cursor = await db.execute(
        f"""SELECT started_at, stopped_at, stream_kind = 'VideoTranscode' as video_transcode
           FROM recorded_plays
           WHERE started_at < ? AND stopped_at > ?{scope.sql}""",
        [end, start, *scope.params],
    )
    # Event order at equal instants: stop (0), day boundary (1), start (2).
    events = []
    for r in await cursor.fetchall():
        video = 1 if r["video_transcode"] else 0
        events.append((_local(r["started_at"], period.tz), 2, video))
        events.append((_local(r["stopped_at"], period.tz), 0, video))
    for day in period.day_keys():
        midnight = datetime.combine(date.fromisoformat(day), time.min, _zone(period.tz))
        events.append((midnight, 1, 0))
    events.sort(key=lambda e: (e[0], e[1]))

    peaks: dict[str, dict] = {}
    active = active_video = 0
    for at, kind, video in events:
        if kind == 0:
            active -= 1
            active_video -= video
            continue
        if kind == 2:
            active += 1
            active_video += video
        day = at.date().isoformat()
        best = peaks.get(day)
        # Among equal peaks, report the moment with the most video transcodes.
        if best is None or (active, active_video) > (best["peak"], best["peak_video_transcode"]):
            peaks[day] = {"date": day, "peak": active, "peak_video_transcode": active_video}
    return period.fill_days(list(peaks.values()), peak=0, peak_video_transcode=0)
