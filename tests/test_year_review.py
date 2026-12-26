"""Year in review: calendar-year bounds, streaks, daypart, page access."""

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx

from empulse.db import review as review_db
from empulse.db.review import _daypart, _hourly, _longest_streak, movie_highlights
from empulse.emby.client import EmbyClient
from empulse.emby.server import EmbyServer
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web.review import _default_review_year, _movie_ratings

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


async def _play(db, started_at, seconds=3600, item_type="Movie", user="u1", item="i1", name="Dune",
                series=None, episode=None, minutes=0, watched=1):
    await db.execute(
        """INSERT INTO history (session_key, user_id, user_name, item_id, item_name, item_type, series_name,
                                season_number, episode_number, runtime_ticks, watched,
                                started_at, stopped_at, duration_seconds)
           VALUES (?, ?, 'Lisa', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [started_at, user, item, name, item_type, series, 1 if episode else None, episode,
         minutes * 600_000_000, watched, started_at, started_at, seconds],
    )
    await db.commit()


def _record(review):
    return {k: review["record"][k] for k in ("episodes", "title")}


def test_longest_streak():
    assert _longest_streak([]) == 0
    assert _longest_streak([0, 5, 5, 0, 5, 5, 5, 0]) == 3


def test_daypart():
    evening = [0] * 24
    evening[20] = 100
    assert _daypart(evening) == {"name": "dusk", "start": 17, "end": 23, "share": 100}
    evening[23] = evening[2] = 25
    assert _daypart(evening) == {"name": "night", "start": 23, "end": 5, "share": 33}
    assert _daypart([0] * 24)["share"] == 0


def test_play_time_is_spread_over_the_hours_it_covers():
    hourly = _hourly([("2025-07-01T20:30:00+00:00", 3 * 3600), ("2025-07-02T20:30:00", 600)], "Europe/Berlin")
    assert {h: s for h, s in enumerate(hourly) if s} == {22: 2400, 23: 3600, 0: 3600, 1: 1800}
    # The clocks go back at 3:00, so the hour from 2 to 3 comes twice.
    autumn = _hourly([("2025-10-26T00:00:00+00:00", 3 * 3600)], "Europe/Berlin")
    assert {h: s for h, s in enumerate(autumn) if s} == {2: 7200, 3: 3600}


async def test_year_uses_display_timezone(db):
    # 23:30 UTC on Dec 31 is already the next year in Berlin.
    await _play(db, "2025-12-31T23:30:00+00:00")
    await _play(db, "2025-06-01T20:00:00+00:00", item_type="Episode")
    await _play(db, "2025-06-02T20:00:00+00:00", user="other")

    assert await review_db.get_review_years(db, "u1", "Europe/Berlin") == [2026, 2025]

    review = await review_db.get_year_review(db, EVERYONE, "u1", 2025, "Europe/Berlin", NOW)
    assert (len(review["movies"]), review["episodes"], review["seconds"]) == (0, 1, 3600)
    assert len(review["daily"]) == 365
    assert review["hourly"][22] == 3600

    running = await review_db.get_year_review(db, EVERYONE, "u1", 2026, "Europe/Berlin", NOW)
    assert len(running["movies"]) == 1
    assert len(running["daily"]) == 305  # Jan 1 to Nov 1


async def test_empty_year_is_all_zero(db):
    review = await review_db.get_year_review(db, EVERYONE, "nobody", 2025, "UTC", NOW)
    assert review["episodes"] == review["seconds"] == review["longest_streak"] == 0
    assert review["series"] == review["movies"] == []


async def test_series_rank_by_play_time_without_movies(db):
    await _play(db, "2025-01-10T20:00:00+00:00", 90000)
    await _play(db, "2025-01-11T20:00:00+00:00", 9000, "Episode", item="d1", series="Dark", episode=1)
    # The second play of episode 2 has a new item ID: imported again, still the same episode.
    for day, item, episode in (("01-15", "e1", 1), ("03-15", "e2", 2), ("03-15", "e3", 3), ("03-16", "e9", 2)):
        await _play(db, f"2025-{day}T20:00:00+00:00", 4000, "Episode", item=item, series="Severance", episode=episode)

    review = await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW)
    assert [(t["title"], t["episodes"], t["seconds"]) for t in review["series"]] == [
        ("Severance", 3, 16000), ("Dark", 1, 9000)
    ]
    assert review["episodes"] == 4
    assert _record(review) == {"episodes": 2, "title": "Severance"}


async def test_record_can_belong_to_a_series_with_less_play_time(db):
    for day in range(1, 5):
        await _play(db, f"2025-01-0{day}T20:00:00+00:00", 9000, "Episode", item=f"a{day}", series="Top", episode=day)
    for episode in range(1, 10):
        await _play(db, f"2025-02-01T1{episode}:00:00+00:00", 1200, "Episode", item=f"b{episode}", series="Binge",
                    episode=episode)

    review = await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW)
    assert review["series"][0]["title"] == "Top"
    assert _record(review) == {"episodes": 9, "title": "Binge"}

    for episode in range(10, 19):
        await _play(db, f"2025-03-01T{episode}:00:00+00:00", 1200, "Episode", item=f"c{episode}", series="Top",
                    episode=episode)
    review = await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW)
    assert _record(review) == {"episodes": 9, "title": "Top"}  # a tie goes to more play time


async def test_audio_is_not_watching(db):
    await _play(db, "2025-01-01T20:00:00+00:00", 7200, "Audio")
    review = await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW)
    assert (review["seconds"], review["days_active"]) == (0, 0)
    assert await review_db.get_review_years(db, "u1") == []


async def test_skipping_the_credits_every_time_still_counts_every_viewing(db):
    for month in range(1, 10):
        await _play(db, f"2025-0{month}-01T20:00:00+00:00", 5904, name="Heat", minutes=120)  # 82 %
    movies = (await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW))["movies"]
    assert [m["viewings"] for m in movies] == [9]


async def test_movie_over_two_evenings_is_one_viewing(db):
    # Paused at 85 % and finished the next day: both plays are flagged as watched.
    await _play(db, "2025-02-01T20:00:00+00:00", 6120, item="m1", name="Dune", minutes=120)
    await _play(db, "2025-02-02T20:00:00+00:00", 1080, item="m1", name="Dune", minutes=120)
    for month in (3, 4):
        await _play(db, f"2025-0{month}-01T20:00:00+00:00", 5400, item="m2", name="Heat", minutes=90)
    await _play(db, "2025-05-01T20:00:00+00:00", 700, item="m3", name="Tenet", minutes=150, watched=0)

    movies = (await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW))["movies"]
    assert [(m["title"], m["viewings"]) for m in movies] == [("Tenet", 0), ("Heat", 2), ("Dune", 1)]


async def _names(db, year=2025):
    review = await review_db.get_year_review(db, EVERYONE, "u1", year, "UTC", NOW)
    return [t["title"] for t in review["series"]], [m["title"] for m in review["movies"]], review


async def _play_id(db, item):
    return (await (await db.execute("SELECT id FROM history WHERE item_id = ?", [item])).fetchone())[0]


async def test_hidden_titles_are_not_named_but_still_count(db):
    await _play(db, "2025-01-01T20:00:00+00:00", 9000, "Episode", item="a1", series="Guilty Pleasure", episode=1)
    await _play(db, "2025-01-01T23:00:00+00:00", 9000, "Episode", item="a2", series="Guilty Pleasure", episode=2)
    await _play(db, "2025-01-02T20:00:00+00:00", 3000, "Episode", item="b1", series="Dark", episode=1)
    await _play(db, "2025-01-03T20:00:00+00:00", 6000, item="m1", name="Heat")
    await _play(db, "2025-01-04T20:00:00+00:00", 6000, item="m2", name="Dune")

    for item in ("a1", "m1"):
        assert await review_db.hide_title(db, "u1", await _play_id(db, item))
    series, movies, review = await _names(db)
    assert (series, movies) == (["Dark"], ["Dune"])
    assert _record(review) == {"episodes": 1, "title": "Dark"}
    assert (review["seconds"], review["episodes"], review["movie_count"]) == (33000, 3, 2)
    assert sorted(t["title"] for t in review["hidden"]) == ["Guilty Pleasure", "Heat"]

    # Any play of the title brings it back, not only the one it was hidden with.
    assert await review_db.show_title(db, "u1", await _play_id(db, "a2"))
    assert (await _names(db))[0] == ["Guilty Pleasure", "Dark"]
    assert not await review_db.hide_title(db, "u2", await _play_id(db, "b1"))


async def _series_play(db, year, item, series, series_id):
    await _play(db, f"{year}-01-01T20:00:00+00:00", 9000, "Episode", item=item, series=series, episode=1)
    await db.execute("UPDATE history SET series_id = ? WHERE item_id = ?", [series_id, item])


async def test_title_stays_hidden_without_the_play_it_was_hidden_with(db):
    await _series_play(db, 2025, "a1", "Old Name", "s1")
    assert await review_db.hide_title(db, "u1", await _play_id(db, "a1"))
    await _series_play(db, 2026, "a2", "Old Name", "s2")
    await db.execute("DELETE FROM history WHERE item_id = 'a1'")
    series, _, review = await _names(db, 2026)
    assert (series, review["record"]) == ([], None)


async def test_title_stays_hidden_under_a_new_name(db):
    await _series_play(db, 2025, "a1", "Old Name", "s1")
    assert await review_db.hide_title(db, "u1", await _play_id(db, "a1"))
    await _series_play(db, 2026, "a2", "New Name", "s1")
    await db.execute("INSERT INTO series_identity VALUES ('s1', 'Old Name', 'New Name')")
    assert (await _names(db))[0] == (await _names(db, 2026))[0] == []

    assert await review_db.show_title(db, "u1", await _play_id(db, "a2"))
    assert (await _names(db))[0] == ["New Name"]


async def test_hiding_does_not_affect_another_title_with_the_same_emby_id(db):
    # Another Emby server gives the same IDs to other titles, see ADR 0002 and 0003.
    await _series_play(db, 2025, "a1", "Old Show", "50")
    await _series_play(db, 2026, "a2", "Other Show", "50")
    await _play(db, "2025-02-01T20:00:00+00:00", item="7", name="Heat")
    await _play(db, "2026-02-01T20:00:00+00:00", item="7", name="Dune")
    await db.execute("INSERT INTO movie_identity VALUES ('7', 'Heat', 0, 'tmdb:1', '7', 'emby', '', 0)")
    await db.execute("INSERT INTO movie_identity VALUES ('7', 'Dune', 0, 'tmdb:2', '7', 'emby', '', 1)")
    for title in ("Old Show", "Heat"):
        row = await (await db.execute("SELECT id FROM history WHERE ? IN (series_name, item_name)", [title])).fetchone()
        assert await review_db.hide_title(db, "u1", row[0])

    assert (await _names(db))[:2] == ([], [])
    assert (await _names(db, 2026))[:2] == (["Other Show"], ["Dune"])


async def test_movie_stays_hidden_once_it_is_identified(db):
    await _play(db, "2025-01-01T20:00:00+00:00", item="m1", name="Heat")
    assert await review_db.hide_title(db, "u1", await _play_id(db, "m1"))
    await db.execute("INSERT INTO movie_identity VALUES ('m1', 'Heat', 0, 'tmdb:949', 'm1', 'emby', '', 1)")
    _, movies, review = await _names(db)
    assert (movies, [t["title"] for t in review["hidden"]]) == ([], ["Heat"])


async def test_banner_posters_are_the_most_played_titles_that_are_not_hidden(db):
    await _series_play(db, 2025, "a1", "Top", "s1")
    await _series_play(db, 2025, "a2", "Hidden", "s2")
    await _play(db, "2025-03-01T20:00:00+00:00", 8000, item="m1", name="Heat")
    await _play(db, "2025-03-02T20:00:00+00:00", 3000, item="m2", name="Dune", user="u2")
    assert await review_db.hide_title(db, "u1", await _play_id(db, "a2"))

    assert await review_db.get_top_posters(db, EVERYONE, 2025, "UTC", NOW) == ["s1", "m1", "m2"]
    assert await review_db.get_top_posters(db, PlayScope(("u2",)), 2025, "UTC", NOW) == ["m2"]


async def test_banner_and_video_show_the_same_poster(db):
    await _series_play(db, 2025, "a1", "Top", "s1")
    await _play(db, "2025-01-02T20:00:00+00:00", item_type="Episode", item="a2", series="Top", episode=2)  # no series ID
    assert await review_db.get_top_posters(db, EVERYONE, 2025, "UTC", NOW) == ["s1"]
    assert (await review_db.get_year_review(db, EVERYONE, "u1", 2025, "UTC", NOW))["series"][0]["poster_id"] == "s1"


async def test_review_users_of_a_year(db):
    await db.execute("INSERT INTO users (emby_user_id, username) VALUES ('u1', 'lisa'), ('u2', 'Ben')")
    await _play(db, "2025-01-01T20:00:00+00:00", 7000)
    await _play(db, "2025-01-02T20:00:00+00:00", 7000)
    await _play(db, "2025-12-31T23:30:00+00:00", user="u2")
    await _play(db, "2025-02-01T20:00:00+00:00", item_type="Audio", user="u3")

    assert await review_db.get_review_users(db, 2025, "UTC", NOW) == [
        {"user_id": "u2", "username": "Ben", "seconds": 3600},
        {"user_id": "u1", "username": "lisa", "seconds": 14000},
    ]
    assert [u["user_id"] for u in await review_db.get_review_users(db, 2025, "Europe/Berlin", NOW)] == ["u1"]
    assert await review_db.get_review_years(db, tz="Europe/Berlin") == [2026, 2025]


def _movie(title, viewings=1, runtime=6000):
    return {"title": title, "poster_id": title, "viewings": viewings, "runtime": runtime, "play_id": 1}


def test_movie_fact_prefers_rewatched_then_rated_then_longest():
    movies = [_movie("A", 0, 20000), _movie("B", runtime=9000), _movie("C")]
    ratings = {"A": 9.9, "B": 6.0, "C": 8.1}

    def fact(movies, ratings):
        found = movie_highlights(movies, ratings)
        return found["movie_fact"], [m["title"] for m in found["movie_wall"]]

    # A was never finished, so it cannot be the best or the longest one.
    assert fact([*movies, _movie("D", 3)], ratings) == ({"kind": "again", "value": 3, "movie": "D"}, ["D", "B", "C", "A"])
    assert fact(movies, ratings) == ({"kind": "best", "value": 8.1, "movie": "C"}, ["C", "B", "A"])
    assert fact(movies, {"B": 5.0}) == ({"kind": "longest", "value": 150, "movie": "B"}, ["B", "C", "A"])
    assert fact([_movie("A", 0)], {}) == (None, ["A"])
    assert fact([], {}) == (None, [])


async def test_leap_year_has_366_days(db):
    assert len((await review_db.get_year_review(db, EVERYONE, "u1", 2024, "UTC", NOW))["daily"]) == 366


def test_default_year_skips_a_year_that_has_just_begun():
    def on(month):
        return datetime(2027, month, 2, tzinfo=timezone.utc)

    assert _default_review_year([2027, 2026], on(1)) == 2026
    assert _default_review_year([2027, 2026], on(12)) == 2027
    assert _default_review_year([2027], on(1)) == 2027
    assert _default_review_year([], on(1)) is None


async def test_ratings_come_from_emby_and_are_optional():
    answers = [
        httpx.Response(200, json={"Items": [
            {"Id": "7", "Type": "Movie", "CommunityRating": 8.8},
            {"Id": "8", "Type": "Movie"},
            {"Id": "9", "Type": "Episode", "CommunityRating": 9.9},
        ]}),
        httpx.Response(503),
    ]
    asked = []

    def handler(request):
        asked.append(dict(request.url.params))
        return answers.pop(0)

    client = EmbyClient(EmbyServer("http://localhost:8096"))
    await client.close()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(emby_client=client)))
    movies = [_movie("7"), _movie("8"), _movie("9")]

    assert await _movie_ratings(request, EVERYONE, movies) == {"7": 8.8}
    assert (asked[0]["Ids"], asked[0]["Fields"]) == ("7,8,9", "CommunityRating")
    assert await _movie_ratings(request, EVERYONE, movies) == {}
    assert await _movie_ratings(request, EVERYONE, []) == {}
    await client.close()
