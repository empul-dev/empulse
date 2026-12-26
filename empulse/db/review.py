"""Year in review: one person's calendar year. See GLOSSARY.md for review year and daypart.

A user_id stands for all users of the person this user is, see db/persons.py.
"""

import json
from collections.abc import Container, Iterable
from datetime import date, datetime, timedelta, timezone

import aiosqlite

from empulse.db.cached import cached
from empulse.db.movies import with_visible_links
from empulse.db.persons import get_person_scope
from empulse.db.stats import with_series_posters
from empulse.period import Period, _local, _zone
from empulse.play_scope import EVERYONE, PlayScope

SERIES_SHOWN = 5
WALL_SIZE = 12
BANNER_POSTERS = 10  # the banner shows five; the others stand in for missing posters
# First hour and the hour after the last one, in the display timezone.
_DAYPARTS = {"night": (23, 5), "dawn": (5, 11), "day": (11, 17), "dusk": (17, 23)}
MIN_BEST_RATING = 7.0  # below this, "your best rated movie" is no compliment

# One episode, also when it was played twice or imported again under a new ID.
_EPISODE_KEY = """CASE WHEN season_number IS NOT NULL AND episode_number IS NOT NULL
                       THEN COALESCE(series_name, '') || '|' || season_number || '|' || episode_number
                       ELSE 'item:' || item_id END"""
# What identifies a title: a movie by its key, an episode by its series.
_TITLE_KEY = "CASE item_type WHEN 'Movie' THEN movie_key ELSE series_name END"
# The review is about watching, so music and audiobooks stay out.
_WATCHED = "COALESCE(item_type, '') NOT IN ('Audio', 'AudioBook')"
_TIME = f"WHERE started_at >= ? AND started_at < ? AND {_WATCHED}"
_IN_YEAR = f"FROM counted_plays {_TIME}"
# For what needs neither the current series_name nor movie_key.
_RECORDED_IN_YEAR = f"FROM recorded_plays {_TIME}"


async def _person_or_everyone(db: aiosqlite.Connection, user_id: str | None) -> PlayScope:
    return EVERYONE if user_id is None else await get_person_scope(db, user_id)


@cached
async def get_review_years(db: aiosqlite.Connection, user_id: str | None = None, tz: str = "UTC") -> list[int]:
    """Local calendar years with counted plays of the user, or of anyone, newest first."""
    scope = await _person_or_everyone(db, user_id)
    cursor = await db.execute(
        f"""SELECT DISTINCT CAST(substr(local_date(started_at, ?), 1, 4) AS INTEGER)
            FROM recorded_plays WHERE {_WATCHED}{scope.sql} ORDER BY 1 DESC""",
        [tz, *scope.params],
    )
    return [r[0] for r in await cursor.fetchall()]


@cached
async def has_review(
    db: aiosqlite.Connection, year: int, user_id: str | None = None, tz: str = "UTC", now: datetime | None = None
) -> bool:
    """Whether the user, or anyone, has something to review in that year."""
    scope = await _person_or_everyone(db, user_id)
    cursor = await db.execute(
        f"SELECT 1 {_RECORDED_IN_YEAR}{scope.sql} LIMIT 1", [*_review_year(year, tz, now).bounds, *scope.params],
    )
    return await cursor.fetchone() is not None


@cached
async def get_top_posters(
    db: aiosqlite.Connection, scope: PlayScope, year: int, tz: str = "UTC", now: datetime | None = None
) -> list[str]:
    """Item IDs of the titles that were played longest in that year. Hidden titles stay out, and those they may not open."""
    cursor = await db.execute(
        f"""SELECT item_type, {_TITLE_KEY} as title_key,
                   CASE item_type WHEN 'Episode' THEN series_name END as series_name,
                   CASE item_type WHEN 'Movie' THEN link_id ELSE COALESCE(NULLIF(series_id, ''), item_id) END as poster_id,
                   movie_key, item_id as played_id, SUM(duration_seconds) as seconds,
                   -- The poster is that of the latest play, for a series the latest one with a series ID.
                   MAX(CASE WHEN item_type = 'Movie' OR series_id <> '' THEN started_at END)
            FROM counted_plays WHERE started_at >= ? AND started_at < ?
                 AND item_type IN ('Movie', 'Episode'){scope.sql}
            GROUP BY 1, 2 HAVING title_key IS NOT NULL ORDER BY seconds DESC, 1, 2""",
        [*_review_year(year, tz, now).bounds, *scope.params],
    )
    hidden = await _hidden_titles(db, scope.user_ids)
    rows = [r for r in await cursor.fetchall() if (r["item_type"], r["title_key"]) not in hidden]
    shown = await with_visible_links(db, scope, rows[:BANNER_POSTERS], "poster_id")
    shown = await with_series_posters(db, scope, shown, "series_name")
    return [r["poster_id"] for r in shown if scope.may_see(r["poster_id"])]


@cached
async def get_review_users(
    db: aiosqlite.Connection, year: int, tz: str = "UTC", now: datetime | None = None
) -> list[dict]:
    """Everyone with something to review in that year, by name."""
    cursor = await db.execute(
        f"""SELECT p.person as user_id, COALESCE(u.username, 'Unknown') as username, SUM(p.duration_seconds) as seconds
            FROM recorded_plays p LEFT JOIN users u ON u.emby_user_id = p.person
            WHERE p.user_id IS NOT NULL AND p.started_at >= ? AND p.started_at < ? AND {_WATCHED}
            GROUP BY 1 ORDER BY username COLLATE NOCASE, p.person""",
        _review_year(year, tz, now).bounds,
    )
    return [dict(r) for r in await cursor.fetchall()]


async def hide_title(db: aiosqlite.Connection, user_id: str, play_id: int) -> bool:
    """Keep the title of this play out of the user's reviews. False if the user has no such play.

    It is hidden for each user of a person, so that it stays hidden if one of them is deleted or unlinked."""
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""INSERT OR REPLACE INTO review_hidden
           SELECT u.value, item_type, CASE item_type WHEN 'Movie' THEN item_id ELSE COALESCE(series_id, '') END,
                  CASE item_type WHEN 'Movie' THEN COALESCE(item_name, '') ELSE series_name END,
                  CASE item_type WHEN 'Movie' THEN COALESCE(year, 0) ELSE 0 END
           FROM history, json_each(?) u WHERE history.id = ?{person_scope.sql}
                AND (item_type = 'Movie' OR (item_type = 'Episode' AND series_name IS NOT NULL))""",
        [json.dumps(person_scope.user_ids), play_id, *person_scope.params],
    )
    await db.commit()
    return cursor.rowcount > 0


async def show_title(db: aiosqlite.Connection, user_id: str, play_id: int) -> bool:
    """Undo hide_title with any play of the title. False if the title was not hidden."""
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"SELECT item_type, {_TITLE_KEY} FROM counted_plays WHERE id = ?{person_scope.sql}", [play_id, *person_scope.params],
    )
    play = await cursor.fetchone()
    rows = (await _hidden_titles(db, person_scope.user_ids)).get(tuple(play), []) if play else []
    await db.executemany("DELETE FROM review_hidden WHERE rowid = ?", [(rowid,) for rowid in rows])
    await db.commit()
    return bool(rows)


async def _hidden_titles(db: aiosqlite.Connection, user_ids: tuple[str, ...] | None) -> dict[tuple[str, str], list[int]]:
    """Rows of review_hidden of these users, or of anyone, by item type and the series name or movie key the title has now."""
    cursor = await db.execute(
        """SELECT r.rowid, r.item_type,
                  CASE r.item_type WHEN 'Movie' THEN COALESCE(m.movie_key, 'item:' || r.item_id)
                                   ELSE COALESCE(s.current_name, r.title) END
           FROM review_hidden r
           LEFT JOIN movie_identity m ON r.item_type = 'Movie' AND m.item_id = r.item_id
                AND m.title = r.title AND m.year = r.year
           LEFT JOIN series_identity s ON r.item_type = 'Episode' AND s.series_id = r.item_id
                AND s.series_name = r.title
           WHERE ? IS NULL OR r.user_id IN (SELECT value FROM json_each(?))""",
        [None if user_ids is None else json.dumps(user_ids)] * 2,
    )
    hidden: dict[tuple[str, str], list[int]] = {}
    for rowid, item_type, key in await cursor.fetchall():
        hidden.setdefault((item_type, key), []).append(rowid)
    return hidden


def _review_year(year: int, tz: str, now: datetime | None) -> Period:
    """The calendar year in the display timezone; a running one ends today."""
    now = now or datetime.now(timezone.utc)
    last_day = min(date(year, 12, 31), now.astimezone(_zone(tz)).date())
    # A Period usually ends today; here it only supplies the day arithmetic for the year.
    return Period((last_day - date(year, 1, 1)).days + 1, tz, last_day)


def _longest_streak(daily: list[int]) -> int:
    best = run = 0
    for seconds in daily:
        run = run + 1 if seconds else 0
        best = max(best, run)
    return best


def _hourly(plays: Iterable[tuple[str, int]], tz: str) -> list[int]:
    """Play time by local hour. A play runs on from its start; pauses within it are not known here."""
    hourly = [0] * 24
    for started_at, seconds in plays:
        at = _local(started_at, tz)
        while seconds > 0:
            step = min(seconds, 3600 - at.minute * 60 - at.second)
            hourly[at.hour] += step
            seconds -= step
            # Through UTC, so that an hour lasts an hour when the clocks change.
            at = (at.astimezone(timezone.utc) + timedelta(seconds=step)).astimezone(at.tzinfo)
    return hourly


def _daypart(hourly: list[int]) -> dict:
    """The daypart of the user, see GLOSSARY.md, with its hours and its share of the play time in percent."""
    total = sum(hourly) or 1
    seconds = {
        name: sum(hourly[(start + i) % 24] for i in range((end - start) % 24)) for name, (start, end) in _DAYPARTS.items()
    }
    # Nearly everyone peaks in the evening, so a third of the time at night wins.
    name = "night" if seconds["night"] / total >= 1 / 3 else max(seconds, key=lambda n: seconds[n])
    start, end = _DAYPARTS[name]
    return {"name": name, "start": start, "end": end, "share": round(100 * seconds[name] / total)}


async def _series(
    db: aiosqlite.Connection, scope: PlayScope, person_scope: PlayScope, review_year: Period, hidden: Container
) -> dict:
    """The series with the most play time, and the binge record."""
    cursor = await db.execute(
        f"""SELECT series_name, local_date(started_at, ?) as day, {_EPISODE_KEY} as episode,
                   NULLIF(series_id, '') as series_id, item_id, SUM(duration_seconds) as seconds,
                   MAX(id) as play_id
            {_IN_YEAR}{person_scope.sql} AND item_type = 'Episode' AND series_name IS NOT NULL
            GROUP BY 1, 2, 3 ORDER BY MAX(started_at)""",
        [review_year.tz, *review_year.bounds, *person_scope.params],
    )
    found: dict[str, dict] = {}
    left_out: dict[str, dict] = {}
    for row in await cursor.fetchall():
        if ("Episode", row["series_name"]) in hidden:
            left_out[row["series_name"]] = {"title": row["series_name"], "play_id": row["play_id"]}
            continue
        entry = found.setdefault(
            row["series_name"],
            {"seconds": 0, "episodes": set(), "days": {}, "poster_id": None},
        )
        entry["seconds"] += row["seconds"]
        entry["episodes"].add(row["episode"])
        entry["days"].setdefault(row["day"], set()).add(row["episode"])
        poster_id = row["series_id"] or entry["poster_id"] or row["item_id"]
        if entry["poster_id"] is None or scope.may_see(poster_id):
            entry["poster_id"] = poster_id
        entry["play_id"] = row["play_id"]
    ranked = sorted(found.items(), key=lambda kv: kv[1]["seconds"], reverse=True)
    # max() keeps the first of equals, so a tie goes to the series with more play time.
    record = max(
        (
            {"episodes": len(episodes), "title": title, "play_id": entry["play_id"]}
            for title, entry in ranked
            for episodes in entry["days"].values()
        ),
        key=lambda r: r["episodes"],
        default=None,
    )
    series = [
        {
            "title": title,
            "poster_id": entry["poster_id"],
            "play_id": entry["play_id"],
            "seconds": entry["seconds"],
            "episodes": len(entry["episodes"]),
        }
        for title, entry in ranked[:SERIES_SHOWN]
    ]
    return {"series": series, "record": record, "hidden": list(left_out.values())}


async def _movies(
    db: aiosqlite.Connection, scope: PlayScope, person_scope: PlayScope, review_year: Period
) -> dict[str, dict]:
    """Every movie of the year by movie key, most recently played last."""
    cursor = await db.execute(
        f"""SELECT id, movie_key, item_name, link_id, item_id as played_id, duration_seconds, watched,
                   COALESCE(runtime_ticks, 0) / 10000000 as runtime
            {_IN_YEAR}{person_scope.sql} AND item_type = 'Movie' ORDER BY started_at""",
        [*review_year.bounds, *person_scope.params],
    )
    movies: dict[str, dict] = {}
    pending: dict[str, int] = {}  # seconds played since the last viewing was complete
    for row in await with_visible_links(db, scope, await cursor.fetchall(), "link_id"):
        key = row["movie_key"]
        viewings = movies.pop(key, {"viewings": 0})["viewings"]
        pending[key] = pending.get(key, 0) + row["duration_seconds"]
        # Watching only the last minutes on the next evening does not complete another viewing.
        if row["watched"] and pending[key] >= row["runtime"] / 2:
            viewings += 1
            pending[key] = 0
        movies[key] = {
            "title": row["item_name"] or "Unknown",
            "poster_id": row["link_id"],
            "play_id": row["id"],
            "runtime": row["runtime"],
            "viewings": viewings,
        }
    return movies


def movie_highlights(movies: list[dict], ratings: dict[str, float]) -> dict:
    """The one fact worth telling about the user's movies, and the posters to show with it."""
    finished = [m for m in movies if m["viewings"]]
    fact = None
    if finished:
        again = max(finished, key=lambda m: m["viewings"])
        best = max(finished, key=lambda m: ratings.get(m["poster_id"], 0))
        longest = max(finished, key=lambda m: m["runtime"])
        rating = ratings.get(best["poster_id"], 0)
        if again["viewings"] >= 2:
            fact = {"kind": "again", "value": again["viewings"], "movie": again}
        elif rating >= MIN_BEST_RATING:
            fact = {"kind": "best", "value": rating, "movie": best}
        elif longest["runtime"]:
            fact = {"kind": "longest", "value": longest["runtime"] // 60, "movie": longest}

    star = fact["movie"] if fact else None
    others = sorted((m for m in movies if m is not star), key=lambda m: not m["viewings"])
    wall = ([star] if star else []) + others
    return {
        "movie_fact": fact and {**fact, "movie": fact["movie"]["title"]},
        "movie_wall": [{k: m[k] for k in ("title", "poster_id", "play_id")} for m in wall[:WALL_SIZE]],
    }


@cached
async def get_year_review(
    db: aiosqlite.Connection,
    scope: PlayScope,
    user_id: str,
    year: int,
    tz: str = "UTC",
    now: datetime | None = None,
) -> dict:
    """The review year of the person this user is. Hidden titles are only listed under "hidden", but still count in the totals.

    *scope* is that of whoever looks at it, for the servers the posters may be from."""
    review_year = _review_year(year, tz, now)
    person_scope = await get_person_scope(db, user_id)
    params = [*review_year.bounds, *person_scope.params]

    cursor = await db.execute(
        f"""SELECT COALESCE(SUM(duration_seconds), 0) as seconds,
                   COUNT(DISTINCT CASE WHEN item_type = 'Episode' THEN {_EPISODE_KEY} END) as episodes
            {_IN_YEAR}{person_scope.sql}""",
        params,
    )
    totals = dict(await cursor.fetchone())

    cursor = await db.execute(
        f"SELECT local_date(started_at, ?) as date, SUM(duration_seconds) as seconds {_RECORDED_IN_YEAR}{person_scope.sql} GROUP BY 1",
        [tz, *params],
    )
    rows = [dict(r) for r in await cursor.fetchall()]
    daily = [d["seconds"] for d in review_year.fill_days(rows, seconds=0)]

    cursor = await db.execute(f"SELECT started_at, duration_seconds {_RECORDED_IN_YEAR}{person_scope.sql}", params)
    hourly = _hourly(await cursor.fetchall(), tz)

    hidden = await _hidden_titles(db, person_scope.user_ids)
    movies = await _movies(db, scope, person_scope, review_year)
    series = await _series(db, scope, person_scope, review_year, hidden)
    named = [movie for key, movie in reversed(movies.items()) if ("Movie", key) not in hidden]
    left_out = [movie for key, movie in movies.items() if ("Movie", key) in hidden]
    return {
        "year": year,
        **totals,
        "daily": daily,
        "hourly": hourly,
        "days_active": sum(1 for s in daily if s),
        "longest_streak": _longest_streak(daily),
        "daypart": _daypart(hourly),
        **series,
        "movie_count": len(movies),
        "movies": named,
        "hidden": series["hidden"] + [{k: m[k] for k in ("title", "play_id")} for m in left_out],
    }
