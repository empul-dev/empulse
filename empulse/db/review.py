"""Year in review: one user's calendar year. See GLOSSARY.md for review year and daypart."""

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
_IN_YEAR = "FROM counted_plays WHERE user_id = ? AND started_at >= ? AND started_at < ?"


async def get_review_years(db: aiosqlite.Connection, user_id: str, tz: str = "UTC") -> list[int]:
    """Local calendar years in which the user has counted plays, newest first."""
    cursor = await db.execute(
        """SELECT DISTINCT CAST(substr(local_date(started_at, ?), 1, 4) AS INTEGER)
           FROM counted_plays WHERE user_id = ? ORDER BY 1 DESC""",
        [tz, user_id],
    )
    return [r[0] for r in await cursor.fetchall()]


def _longest_streak(daily: list[int]) -> int:
    best = run = 0
    for seconds in daily:
        run = run + 1 if seconds else 0
        best = max(best, run)
    return best


def _daypart(hourly: list[int]) -> str:
    """The part of the day with the most play time (hours in the display timezone)."""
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


async def _series(db: aiosqlite.Connection, user_id: str, period: Period) -> list[dict]:
    """The series with the most play time, each with its running total per month."""
    cursor = await db.execute(
        f"""SELECT series_name, local_date(started_at, ?) as day, {_EPISODE_KEY} as episode,
                   NULLIF(series_id, '') as series_id, item_id, SUM(duration_seconds) as seconds
            {_IN_YEAR} AND item_type = 'Episode' AND series_name IS NOT NULL
            GROUP BY 1, 2, 3 ORDER BY MAX(started_at)""",
        [period.tz, user_id, *period.bounds],
    )
    found: dict[str, dict] = {}
    for row in await cursor.fetchall():
        entry = found.setdefault(
            row["series_name"],
            {"months": [0] * period.last_day.month, "episodes": set(), "days": {}, "poster_id": None},
        )
        entry["months"][int(row["day"][5:7]) - 1] += row["seconds"]
        entry["episodes"].add(row["episode"])
        entry["days"].setdefault(row["day"], set()).add(row["episode"])
        entry["poster_id"] = row["series_id"] or entry["poster_id"] or row["item_id"]
    top = sorted(found.items(), key=lambda kv: sum(kv[1]["months"]), reverse=True)[:SERIES_SHOWN]
    return [
        {
            "title": title,
            "poster_id": entry["poster_id"],
            "seconds": sum(entry["months"]),
            "episodes": len(entry["episodes"]),
            "best_day": max(len(episodes) for episodes in entry["days"].values()),
            "months": list(accumulate(entry["months"])),
        }
        for title, entry in top
    ]


async def _movies(db: aiosqlite.Connection, user_id: str, period: Period) -> list[dict]:
    """Every movie of the year once, most recently played first."""
    # SQLite takes the bare columns from the row with MAX(started_at).
    cursor = await db.execute(
        f"""SELECT item_name, link_id, runtime_ticks, MAX(started_at),
                   SUM(duration_seconds) as seconds, SUM(watched) as finished
            {_IN_YEAR} AND item_type = 'Movie'
            GROUP BY movie_key ORDER BY MAX(started_at) DESC""",
        [user_id, *period.bounds],
    )
    movies = []
    for row in await cursor.fetchall():
        runtime = (row["runtime_ticks"] or 0) // 10_000_000
        # Finishing the last minutes on the next evening is not a second viewing.
        by_time = round(row["seconds"] / runtime) if runtime else 1
        movies.append(
            {
                "title": row["item_name"] or "Unknown",
                "poster_id": row["link_id"],
                "runtime": runtime,
                "viewings": min(row["finished"] or 0, max(1, by_time)),
            }
        )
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
        "movie_fact": fact and {"kind": fact["kind"], "value": fact["value"]},
        "movie_wall": [{k: m[k] for k in ("title", "poster_id")} for m in wall[:WALL_SIZE]],
    }


async def get_year_review(
    db: aiosqlite.Connection,
    user_id: str,
    year: int,
    tz: str = "UTC",
    now: datetime | None = None,
) -> dict:
    """A user's calendar year in the display timezone; a running year ends today."""
    now = now or datetime.now(timezone.utc)
    last_day = min(date(year, 12, 31), now.astimezone(_zone(tz)).date())
    period = Period((last_day - date(year, 1, 1)).days + 1, tz, last_day)
    bounds = [user_id, *period.bounds]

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
    daily = [d["seconds"] for d in period.fill_days(rows, seconds=0)]

    cursor = await db.execute(
        f"SELECT local_hour(started_at, ?) as hour, SUM(duration_seconds) as seconds {_IN_YEAR} GROUP BY 1",
        [tz, *bounds],
    )
    by_hour = {r["hour"]: r["seconds"] for r in await cursor.fetchall()}
    hourly = [by_hour.get(h, 0) for h in range(24)]

    return {
        "year": year,
        **totals,
        "daily": daily,
        "hourly": hourly,
        "days_active": sum(1 for s in daily if s),
        "longest_streak": _longest_streak(daily),
        "daypart": _daypart(hourly),
        "series": await _series(db, user_id, period),
        "movies": await _movies(db, user_id, period),
    }
