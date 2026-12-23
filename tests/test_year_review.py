"""Year in review: calendar-year bounds, streaks, daypart, page access."""

from datetime import datetime, timezone

from empulse.db import stats as stats_db
from empulse.db.stats import _daypart, _longest_streak
from empulse.web.router import _default_review_year

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


async def _play(db, started_at, seconds=3600, item_type="Movie", user="u1", item="i1", name="Dune", series=None):
    await db.execute(
        """INSERT INTO history (session_key, user_id, user_name, item_id, item_name, item_type, series_name,
                                started_at, stopped_at, duration_seconds)
           VALUES (?, ?, 'Lisa', ?, ?, ?, ?, ?, ?, ?)""",
        [started_at, user, item, name, item_type, series, started_at, started_at, seconds],
    )
    await db.commit()


def test_longest_streak():
    assert _longest_streak([]) == 0
    assert _longest_streak([0, 5, 5, 0, 5, 5, 5, 0]) == 3


def test_daypart():
    evening = [0] * 24
    evening[20] = 100
    assert _daypart(evening) == "dusk"
    evening[23] = 50
    assert _daypart(evening) == "night"
    assert _daypart([0] * 24) in {"night", "dawn", "day", "dusk"}


async def test_year_uses_display_timezone(db):
    # 23:30 UTC on Dec 31 is already the next year in Berlin.
    await _play(db, "2025-12-31T23:30:00+00:00")
    await _play(db, "2025-06-01T20:00:00+00:00", item_type="Episode")
    await _play(db, "2025-06-02T20:00:00+00:00", user="other")

    assert await stats_db.get_review_years(db, "u1", "Europe/Berlin") == [2026, 2025]

    review = await stats_db.get_year_review(db, "u1", 2025, "Europe/Berlin", NOW)
    assert (review["plays"], review["movies"], review["episodes"]) == (1, 0, 1)
    assert len(review["daily"]) == 365
    assert review["hourly"][22] == 3600

    running = await stats_db.get_year_review(db, "u1", 2026, "Europe/Berlin", NOW)
    assert running["plays"] == 1
    assert len(running["daily"]) == 305  # Jan 1 to Nov 1


async def test_empty_year_is_all_zero(db):
    review = await stats_db.get_year_review(db, "nobody", 2025, "UTC", NOW)
    assert review["plays"] == review["seconds"] == review["longest_streak"] == 0
    assert review["top_titles"] == []


async def test_titles_rank_by_play_time_with_running_monthly_totals(db):
    await _play(db, "2025-01-10T20:00:00+00:00", 9000)
    for month, episode in ((1, "e1"), (3, "e2"), (3, "e3")):
        await _play(db, f"2025-{month:02}-15T20:00:00+00:00", 4000, "Episode",
                    item=episode, name=episode, series="Severance")

    titles = (await stats_db.get_year_review(db, "u1", 2025, "UTC", NOW))["top_titles"]
    assert [(t["title"], t["plays"], t["seconds"]) for t in titles] == [
        ("Severance", 3, 12000), ("Dune", 1, 9000)
    ]
    assert titles[0]["months"] == [4000, 4000] + [12000] * 10
    assert titles[1]["months"] == [9000] * 12


async def test_leap_year_has_366_days(db):
    assert len((await stats_db.get_year_review(db, "u1", 2024, "UTC", NOW))["daily"]) == 366


def test_default_year_skips_a_year_that_has_just_begun():
    def on(month):
        return datetime(2027, month, 2, tzinfo=timezone.utc)

    assert _default_review_year([2027, 2026], on(1)) == 2026
    assert _default_review_year([2027, 2026], on(12)) == 2027
    assert _default_review_year([2027], on(1)) == 2027
    assert _default_review_year([], on(1)) is None
