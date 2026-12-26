"""Faster queries must still pick the same rows, posters and names."""

from datetime import date

from empulse.db import history as history_db, stats as stats_db
from empulse.period import Period
from empulse.play_scope import EVERYONE

JANUARY = Period(31, "UTC", date(2026, 1, 31))


async def play(db, day, **fields):
    row = {
        "session_key": "s", "user_id": "u1", "user_name": "Alice", "item_id": f"e{day}", "item_name": f"Episode {day}",
        "item_type": "Episode", "series_name": "Andor", "series_id": "andor", "duration_seconds": 1800,
        "started_at": f"2026-01-{day:02d}T20:00:00", "stopped_at": f"2026-01-{day:02d}T21:00:00", **fields,
    }
    await history_db.insert_history(db, row)


async def rename(db, series_id, old, new):
    await db.execute("INSERT INTO series_identity VALUES (?, ?, ?)", [series_id, old, new])
    await db.commit()


async def posters(db):
    watched = await stats_db.get_most_watched_shows(db, EVERYONE, JANUARY)
    popular = await stats_db.get_most_popular_shows(db, EVERYONE, JANUARY)
    library = await stats_db.get_library_top_items(db, EVERYONE, "Episode", JANUARY)
    user = await stats_db.get_user_most_watched(db, EVERYONE, "u1", JANUARY)
    found = [{r["series_name"]: r["poster_id"] for r in rows} for rows in (watched, popular)]
    found += [{r["title"]: r["poster_id"] for r in rows} for rows in (library, user)]
    assert all(f == found[0] for f in found)
    return found[0]


async def test_a_series_has_the_poster_of_its_latest_play_with_a_series_id(db):
    await play(db, 1, series_id="old")
    await play(db, 2, series_id="new")
    await play(db, 3, series_id="")
    await play(db, 4, series_name="Severance", series_id="severance")
    assert await posters(db) == {"Andor": "new", "Severance": "severance"}


async def test_a_series_without_any_id_has_the_poster_of_an_episode(db):
    await play(db, 1, series_id="")
    assert await posters(db) == {"Andor": "e1"}


async def test_the_poster_of_a_renamed_series_can_come_from_either_name(db):
    await play(db, 1, series_name="Star Wars: Andor", series_id="andor")
    await play(db, 2, series_name="Star Wars", series_id="other")
    await rename(db, "andor", "Star Wars: Andor", "Andor")
    assert await posters(db) == {"Andor": "andor", "Star Wars": "other"}


async def test_a_name_that_now_belongs_to_another_series_does_not_count_for_the_old_one(db):
    await play(db, 1, series_id="a")
    await play(db, 2, series_id="b")
    await rename(db, "a", "Andor", "Andor (2022)")
    assert (await stats_db.get_series_stats(db, EVERYONE, "Andor"))["all_time"]["plays"] == 1
    assert (await stats_db.get_series_stats(db, EVERYONE, "Andor (2022)"))["all_time"]["plays"] == 1
    assert [u["plays"] for u in await stats_db.get_series_user_stats(db, EVERYONE, "Andor (2022)")] == [1]


async def test_pages_of_a_sorted_history_show_every_play_once(db):
    for day in range(1, 31):
        await play(db, day, user_name="Alice" if day % 2 else "Bob")
    pages = [
        await history_db.get_history(db, EVERYONE, limit=7, offset=offset, sort_by="user", sort_order="asc")
        for offset in range(0, 30, 7)
    ]
    ids = [row["id"] for page in pages for row in page]
    assert ids == [*range(1, 31, 2), *range(2, 31, 2)]


async def test_plays_that_started_together_are_listed_newest_first(db):
    for seconds in (5000, 3000, 4000):
        await play(db, 1, duration_seconds=seconds)
    assert [r["id"] for r in await history_db.get_history(db, EVERYONE)] == [3, 2, 1]
    assert [r["id"] for r in await history_db.get_history(db, EVERYONE, sort_order="asc")] == [1, 2, 3]


async def test_users_with_equal_plays_keep_a_fixed_order(db):
    for user in ("u3", "u1", "u2"):
        await play(db, 1, user_id=user)
    assert [u["user_id"] for u in await stats_db.get_series_user_stats(db, EVERYONE, "Andor")] == ["u1", "u2", "u3"]
    assert [u["user_id"] for u in await stats_db.get_item_user_stats(db, EVERYONE, "e1")] == ["u1", "u2", "u3"]
