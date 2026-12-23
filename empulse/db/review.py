"""Year in review: one user's calendar year. See GLOSSARY.md for review year and daypart."""

from collections.abc import Container
from datetime import date, datetime, timezone
from itertools import accumulate

import aiosqlite

from empulse.period import Period, _zone

SERIES_SHOWN = 5
WALL_SIZE = 12
MIN_BEST_RATING = 7.0  # below this, "your best rated movie" is no compliment

# One episode, also when it was played twice or imported again under a new ID.
_EPISODE_KEY = """CASE WHEN season_number IS NOT NULL AND episode_number IS NOT NULL
                       THEN COALESCE(series_name, '') || '|' || season_number || '|' || episode_number
                       ELSE 'item:' || item_id END"""
# The review is about watching, so music and audiobooks stay out.
_WATCHED = "COALESCE(item_type, '') NOT IN ('Audio', 'AudioBook')"
_IN_YEAR = f"FROM counted_plays WHERE user_id = ? AND started_at >= ? AND started_at < ? AND {_WATCHED}"
# What makes two plays the same title. Other item types have no title to hide.
_TITLE_KEY = "CASE {0}.item_type WHEN 'Movie' THEN {0}.movie_key WHEN 'Episode' THEN {0}.series_name END"
_HIDDEN_PLAYS = """review_hidden r JOIN counted_plays p ON p.user_id = r.user_id AND p.item_type = r.item_type
    AND CASE r.item_type WHEN 'Movie' THEN p.movie_key = r.title_key OR p.item_id = r.emby_id
                         ELSE p.series_name = r.title_key OR p.series_id = r.emby_id END"""


async def get_review_years(db: aiosqlite.Connection, user_id: str | None = None, tz: str = "UTC") -> list[int]:
    """Local calendar years with counted plays of the user, or of anyone, newest first."""
    cursor = await db.execute(
        f"""SELECT DISTINCT CAST(substr(local_date(started_at, ?), 1, 4) AS INTEGER)
            FROM counted_plays WHERE (? IS NULL OR user_id = ?) AND {_WATCHED} ORDER BY 1 DESC""",
        [tz, user_id, user_id],
    )
    return [r[0] for r in await cursor.fetchall()]


async def has_review(
    db: aiosqlite.Connection, year: int, user_id: str | None = None, tz: str = "UTC", now: datetime | None = None
) -> bool:
    """Whether the user, or anyone, has something to review in that year."""
    cursor = await db.execute(
        f"""SELECT 1 FROM counted_plays WHERE (? IS NULL OR user_id = ?)
            AND started_at >= ? AND started_at < ? AND {_WATCHED} LIMIT 1""",
        [user_id, user_id, *_review_year(year, tz, now).bounds],
    )
    return await cursor.fetchone() is not None


async def get_review_users(
    db: aiosqlite.Connection, year: int, tz: str = "UTC", now: datetime | None = None
) -> list[dict]:
    """Everyone with something to review in that year, by name."""
    cursor = await db.execute(
        f"""SELECT p.user_id, COALESCE(u.username, 'Unknown') as username, SUM(p.duration_seconds) as seconds
            FROM counted_plays p LEFT JOIN users u ON u.emby_user_id = p.user_id
            WHERE p.user_id IS NOT NULL AND p.started_at >= ? AND p.started_at < ? AND {_WATCHED}
            GROUP BY 1 ORDER BY username COLLATE NOCASE""",
        _review_year(year, tz, now).bounds,
    )
    return [dict(r) for r in await cursor.fetchall()]


async def hide_title(db: aiosqlite.Connection, user_id: str, play_id: int) -> bool:
    """Keep the title of this play out of the user's reviews. False if the user has no such play."""
    cursor = await db.execute(
        f"""SELECT p.item_type, {_TITLE_KEY.format("p")} as title_key,
                   CASE p.item_type WHEN 'Movie' THEN p.item_id ELSE NULLIF(p.series_id, '') END as emby_id
            FROM counted_plays p WHERE p.id = ? AND p.user_id = ?""",
        [play_id, user_id],
    )
    title = await cursor.fetchone()
    if not title or title["title_key"] is None:
        return False
    await db.execute("INSERT OR IGNORE INTO review_hidden VALUES (?, ?, ?, ?)", [user_id, *title])
    await db.commit()
    return True


async def show_title(db: aiosqlite.Connection, user_id: str, play_id: int) -> bool:
    """Undo hide_title with any play of the title. False if the title was not hidden."""
    cursor = await db.execute(
        f"""DELETE FROM review_hidden WHERE rowid IN (
                SELECT r.rowid FROM {_HIDDEN_PLAYS}
                JOIN counted_plays one ON one.id = ? AND one.user_id = ? AND one.item_type = p.item_type
                     AND {_TITLE_KEY.format("one")} = {_TITLE_KEY.format("p")})""",
        [play_id, user_id],
    )
    await db.commit()
    return cursor.rowcount > 0


async def _hidden_titles(db: aiosqlite.Connection, user_id: str) -> dict[tuple[str, str], dict]:
    """Hidden titles by item type and the series name or movie key they have now."""
    cursor = await db.execute(
        f"""SELECT p.item_type, {_TITLE_KEY.format("p")} as title_key, MAX(p.id) as play_id,
                   CASE p.item_type WHEN 'Movie' THEN COALESCE(p.item_name, 'Unknown') ELSE p.series_name END as title
            FROM {_HIDDEN_PLAYS} WHERE r.user_id = ? GROUP BY 1, 2""",
        [user_id],
    )
    return {
        (r["item_type"], r["title_key"]): {"title": r["title"], "play_id": r["play_id"]}
        for r in await cursor.fetchall()
    }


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


def _daypart(hourly: list[int]) -> str:
    """The daypart of the user, see GLOSSARY.md (hours in the display timezone)."""
    total = sum(hourly) or 1
    parts = {
        "night": sum(hourly[:5]) + hourly[23],
        "dawn": sum(hourly[5:11]),
        "day": sum(hourly[11:17]),
        "dusk": sum(hourly[17:23]),
    }
    # Nearly everyone peaks in the evening, so a third of the time at night wins.
    if parts["night"] / total >= 1 / 3:
        return "night"
    return max(parts, key=lambda p: parts[p])


async def _series(db: aiosqlite.Connection, user_id: str, review_year: Period, hidden: Container) -> dict:
    """The series with the most play time, with running totals per month, and the binge record."""
    cursor = await db.execute(
        f"""SELECT series_name, local_date(started_at, ?) as day, {_EPISODE_KEY} as episode,
                   NULLIF(series_id, '') as series_id, item_id, SUM(duration_seconds) as seconds,
                   MAX(id) as play_id
            {_IN_YEAR} AND item_type = 'Episode' AND series_name IS NOT NULL
            GROUP BY 1, 2, 3 ORDER BY MAX(started_at)""",
        [review_year.tz, user_id, *review_year.bounds],
    )
    found: dict[str, dict] = {}
    for row in await cursor.fetchall():
        if ("Episode", row["series_name"]) in hidden:
            continue
        entry = found.setdefault(
            row["series_name"],
            {"months": [0] * review_year.last_day.month, "episodes": set(), "days": {}, "poster_id": None},
        )
        entry["months"][int(row["day"][5:7]) - 1] += row["seconds"]
        entry["episodes"].add(row["episode"])
        entry["days"].setdefault(row["day"], set()).add(row["episode"])
        entry["poster_id"] = row["series_id"] or entry["poster_id"] or row["item_id"]
        entry["play_id"] = row["play_id"]
    ranked = sorted(found.items(), key=lambda kv: sum(kv[1]["months"]), reverse=True)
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
            "seconds": sum(entry["months"]),
            "episodes": len(entry["episodes"]),
            "months": list(accumulate(entry["months"])),
        }
        for title, entry in ranked[:SERIES_SHOWN]
    ]
    return {"series": series, "record": record}


async def _movies(db: aiosqlite.Connection, user_id: str, review_year: Period) -> dict[str, dict]:
    """Every movie of the year by movie key, most recently played last."""
    cursor = await db.execute(
        f"""SELECT id, movie_key, item_name, link_id, duration_seconds, watched,
                   COALESCE(runtime_ticks, 0) / 10000000 as runtime
            {_IN_YEAR} AND item_type = 'Movie' ORDER BY started_at""",
        [user_id, *review_year.bounds],
    )
    movies: dict[str, dict] = {}
    pending: dict[str, int] = {}  # seconds played since the last viewing was complete
    for row in await cursor.fetchall():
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


async def get_year_review(
    db: aiosqlite.Connection,
    user_id: str,
    year: int,
    tz: str = "UTC",
    now: datetime | None = None,
) -> dict:
    """A user's review year. Hidden titles are not named, but still count in the totals."""
    review_year = _review_year(year, tz, now)
    bounds = [user_id, *review_year.bounds]

    cursor = await db.execute(
        f"""SELECT COALESCE(SUM(duration_seconds), 0) as seconds,
                   COUNT(DISTINCT CASE WHEN item_type = 'Episode' THEN {_EPISODE_KEY} END) as episodes
            {_IN_YEAR}""",
        bounds,
    )
    totals = dict(await cursor.fetchone())

    cursor = await db.execute(
        f"SELECT local_date(started_at, ?) as date, SUM(duration_seconds) as seconds {_IN_YEAR} GROUP BY 1",
        [tz, *bounds],
    )
    rows = [dict(r) for r in await cursor.fetchall()]
    daily = [d["seconds"] for d in review_year.fill_days(rows, seconds=0)]

    cursor = await db.execute(
        f"SELECT local_hour(started_at, ?) as hour, SUM(duration_seconds) as seconds {_IN_YEAR} GROUP BY 1",
        [tz, *bounds],
    )
    by_hour = {r["hour"]: r["seconds"] for r in await cursor.fetchall()}
    hourly = [by_hour.get(h, 0) for h in range(24)]

    hidden = await _hidden_titles(db, user_id)
    movies = await _movies(db, user_id, review_year)
    return {
        "year": year,
        **totals,
        "daily": daily,
        "hourly": hourly,
        "days_active": sum(1 for s in daily if s),
        "longest_streak": _longest_streak(daily),
        "daypart": _daypart(hourly),
        **await _series(db, user_id, review_year, hidden),
        "movie_count": len(movies),
        "movies": [movie for key, movie in reversed(movies.items()) if ("Movie", key) not in hidden],
        "hidden": list(hidden.values()),
    }
