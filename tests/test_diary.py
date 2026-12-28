"""The diary over HTTP: what counts as an entry, and whose it is."""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.database import get_db
from empulse.db import diary as diary_db
from empulse.emby.models import EmbySessionInfo
from empulse.web import diary as diary_web
from empulse.web.auth import COOKIE_NAME
from tests.test_access_per_server import two  # noqa: F401
from tests.test_choose_server import SELECTOR, choose
from tests.test_linked_users_access import assign_plays, link, remove
from tests.test_login_per_server import embys  # noqa: F401
from tests.test_same_title import add_play, identified, movie, series
from tests.test_server_outages import cinemas, start, synced, until  # noqa: F401
from tests.test_web import _create_viewer_session, client  # noqa: F401


@pytest.fixture
async def lisa(client):  # noqa: F811
    """The app with Lisa signed in, who is no admin."""
    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "lisa", "Lisa"))
    return client


async def play(client, at, minutes=100, item="heat", name="Heat", of=120, watched=1, user="lisa", **fields):  # noqa: F811
    """A play of a movie that started *at* and ran for *minutes* of its runtime."""
    row = {
        "session_key": f"{item} {at}", "user_id": user, "item_id": item, "item_name": name, "item_type": "Movie", "year": 1995,
        "runtime_ticks": of and of * 600_000_000, "started_at": f"{at}:00+00:00", "stopped_at": f"{at}:00+00:00",
        "duration_seconds": minutes * 60, "percent_complete": of and min(100, 100 * minutes / of), "watched": watched, **fields,
    }
    await client._test_db.execute(
        f"INSERT INTO history ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
    await client._test_db.commit()


async def diary(client, user="lisa"):  # noqa: F811
    answer = await client.get(f"/api/users/{user}/diary")
    assert answer.status_code == 200
    return answer.json()


async def entries(client):  # noqa: F811
    """Day, title and whether it was finished, oldest first."""
    found = await diary(client)
    return [(e["day"], found["titles"][e["title"]]["name"], e["finished"]) for e in found["entries"]]


async def test_a_movie_is_an_entry_with_its_day_time_and_length(lisa):
    await play(lisa, "2026-03-01T20:15")
    assert await diary(lisa) == {
        "titles": [{"id": "heat", "name": "Heat", "year": 1995, "type": "Movie"}],
        "entries": [{"title": 0, "day": "2026-03-01", "time": "20:15", "time_is_end": False, "seconds": 6000, "finished": True,
                     "stopped_at": None, "episodes": []}],
    }


async def test_several_plays_of_a_day_are_one_entry(lisa):
    await play(lisa, "2026-03-01T18:00", 50, watched=0)
    await play(lisa, "2026-03-01T21:00", 60)
    [entry] = (await diary(lisa))["entries"]
    assert (entry["time"], entry["seconds"], entry["finished"], entry["stopped_at"]) == ("18:00", 110 * 60, True, None)


async def test_days_begin_at_midnight_in_the_display_timezone(lisa):
    await play(lisa, "2026-03-01T22:30")
    await play(lisa, "2026-03-01T23:30", item="dune", name="Dune")
    lisa._test_app.state.display_settings = {"timezone": "Europe/Berlin"}
    assert [(e["day"], e["time"]) for e in (await diary(lisa))["entries"]] == [("2026-03-01", "23:30"), ("2026-03-02", "00:30")]
    lisa._test_app.state.display_settings = {"timezone": "America/New_York"}
    assert [(e["day"], e["time"]) for e in (await diary(lisa))["entries"]] == [("2026-03-01", "17:30"), ("2026-03-01", "18:30")]


async def test_the_title_watched_last_is_the_last_entry_of_a_day(lisa):
    await episode(lisa, "2026-03-01T17:00", 1)
    await play(lisa, "2026-03-01T18:00")
    await episode(lisa, "2026-03-01T21:00", 2)
    assert [name for _, name, _ in await entries(lisa)] == ["Heat", "Lost"]


async def test_short_plays_are_left_out_unless_they_finished_the_title(lisa):
    await play(lisa, "2026-03-01T20:00", 9, watched=0)
    await play(lisa, "2026-03-02T20:00", 10, watched=0)
    await play(lisa, "2026-03-03T20:00", 6, item="short", name="Bao", of=7)
    assert await entries(lisa) == [("2026-03-02", "Heat", False), ("2026-03-03", "Bao", True)]


async def test_without_any_entry_the_diary_is_empty(lisa):
    await play(lisa, "2026-03-01T20:00", 2, watched=0)
    assert await diary(lisa) == {"titles": [], "entries": []}


async def test_a_movie_over_two_evenings_is_finished_once(lisa):
    await play(lisa, "2026-03-01T20:00", 70, watched=0, percent_complete=58.3)
    await play(lisa, "2026-03-02T20:00", 50, percent_complete=100)
    assert await entries(lisa) == [("2026-03-01", "Heat", False), ("2026-03-02", "Heat", True)]
    assert [e["stopped_at"] for e in (await diary(lisa))["entries"]] == [58.3, None]


async def test_the_credits_on_the_next_evening_do_not_finish_it_again(lisa):
    await play(lisa, "2026-03-01T20:00", 105, percent_complete=87.5)
    await play(lisa, "2026-03-02T20:00", 15, percent_complete=100)
    found = (await diary(lisa))["entries"]
    # It was not stopped at 100 % either
    assert [(e["finished"], e["stopped_at"]) for e in found] == [(True, None), (False, None)]


async def continued(client, at, until, minutes=120, **fields):  # noqa: F811
    """A play that was continued within a day is one row, from the first start to the last end."""
    await play(client, at, minutes, stopped_at=f"{until}:00+00:00", **fields)


async def days_and_times(client):  # noqa: F811
    return [(e["day"], e["time"], e["time_is_end"]) for e in (await diary(client))["entries"]]


@pytest.mark.parametrize("until, entry", [
    ("2026-03-02T21:00", ("2026-03-02", "21:00", True)),
    ("2026-03-03T00:30", ("2026-03-02", "00:30", True)),  # the second evening ran past midnight
    ("2026-03-01T23:30", ("2026-03-01", "20:00", False)),  # only a break for dinner
    ("2026-03-02T00:30", ("2026-03-01", "20:00", False)),
])
async def test_a_movie_continued_the_next_evening_is_on_the_evening_it_was_finished(lisa, until, entry):
    await continued(lisa, "2026-03-01T20:00", until)
    assert await days_and_times(lisa) == [entry]


async def test_a_long_pause_is_a_break_too(lisa):
    await continued(lisa, "2026-03-01T20:00", "2026-03-02T21:00", paused_seconds=23 * 3600)
    assert await days_and_times(lisa) == [("2026-03-02", "21:00", True)]


def pauses(*times):
    """The pauses of a play, each with its start, its end and the minute it was at."""
    return json.dumps([{"start": f"{began}:00+00:00", "end": f"{ended}:00+00:00", "position_ticks": minute * 600_000_000}
                       for began, ended, minute in times])


@pytest.mark.parametrize("until, minutes, events, entry", [
    # Left paused until the next morning: during the credits, in the middle, and after a break for dinner
    ("2026-03-02T08:50", 110, [("2026-03-01T21:50", "2026-03-02T08:50", 110)], ("2026-03-01", "20:00", False)),
    ("2026-03-02T08:50", 50, [("2026-03-01T20:50", "2026-03-02T08:50", 50)], ("2026-03-01", "20:00", False)),
    ("2026-03-02T00:50", 110, [("2026-03-01T20:30", "2026-03-01T22:30", 30), ("2026-03-01T23:50", "2026-03-02T00:50", 110)],
     ("2026-03-01", "20:00", False)),
    # The credits followed the next evening, or the second half did
    ("2026-03-02T20:10", 120, [("2026-03-01T21:50", "2026-03-02T20:00", 110)], ("2026-03-01", "20:00", False)),
    ("2026-03-02T21:00", 120, [("2026-03-01T21:00", "2026-03-02T20:00", 60)], ("2026-03-02", "21:00", True)),
    # Continued the next evening, and then left paused
    ("2026-03-03T08:00", 120, [("2026-03-02T21:00", "2026-03-03T08:00", 119)], ("2026-03-02", "21:00", True)),
])
async def test_a_pause_after_the_end_does_not_move_a_movie(lisa, until, minutes, events, entry):
    await continued(lisa, "2026-03-01T20:00", until, minutes, pause_events=pauses(*events))
    assert await days_and_times(lisa) == [entry]


async def test_continued_plays_are_in_the_order_of_their_last_evening(lisa):
    await continued(lisa, "2026-03-01T20:00", "2026-03-02T23:00")
    await play(lisa, "2026-03-01T22:00", item="dune", name="Dune")
    await play(lisa, "2026-03-02T18:00", item="alien", name="Alien")
    assert [name for _, name, _ in await entries(lisa)] == ["Dune", "Alien", "Heat"]


async def test_episodes_are_in_the_order_they_were_watched_that_day(lisa):
    await episode(lisa, "2026-03-01T20:00", 1, stopped_at="2026-03-02T21:00:00+00:00")
    await episode(lisa, "2026-03-02T18:00", 2)
    [entry] = (await diary(lisa))["entries"]
    assert [(e["number"], e["time"], e["time_is_end"]) for e in entry["episodes"]] == [(2, "18:00", False), (1, "21:00", True)]
    assert (entry["time"], entry["time_is_end"]) == ("18:00", False)


@pytest.mark.parametrize("stopped_at, hours, evening, plays", [
    (60, 22, "second", 1),
    (110, 22, "first", 2),  # only the credits were left
    (110, 3, "first", 1),
])
async def test_the_recorder_and_the_diary_agree_on_the_evening(lisa, sample_emby_session_data, stopped_at, hours, evening, plays):
    db, tracker, minute = lisa._test_db, SessionStateTracker(), 600_000_000
    processor = ActivityProcessor(tracker, lambda: db)
    session = sample_emby_session_data
    session["UserId"] = "lisa"
    session["NowPlayingItem"]["RunTimeTicks"] = 120 * minute

    async def watch_until(position):
        session["PlayState"]["PositionTicks"] = position * minute
        await processor.process_sessions([EmbySessionInfo(**session)])

    await watch_until(stopped_at)
    await processor.process_sessions([])
    now = datetime.now(timezone.utc)
    await db.execute("UPDATE history SET started_at = ?, stopped_at = ?, duration_seconds = ?",
                     [(now - timedelta(hours=hours + 1)).isoformat(), (now - timedelta(hours=hours)).isoformat(), stopped_at * 60])
    await watch_until(stopped_at)
    await watch_until(119)
    await processor.process_sessions([])
    [entry] = (await diary(lisa))["entries"]
    is_second = evening == "second"
    day = (now - timedelta(hours=1 if is_second else hours + 1)).date().isoformat()
    assert (entry["day"], entry["finished"], entry["time_is_end"]) == (day, True, is_second)
    assert (await db.execute_fetchall("SELECT COUNT(*) FROM history"))[0][0] == plays


async def test_skipping_to_the_end_later_is_marked_too(lisa):
    await play(lisa, "2026-01-01T20:00")
    await play(lisa, "2026-05-01T20:00", 15, percent_complete=95)
    assert [(e["finished"], e["stopped_at"]) for e in (await diary(lisa))["entries"]] == [(True, None), (False, 95)]


async def test_skipping_to_the_end_does_not_finish_it(lisa):
    await play(lisa, "2026-03-01T20:00", 15, percent_complete=95)
    [entry] = (await diary(lisa))["entries"]
    assert (entry["finished"], entry["stopped_at"]) == (False, 95)


async def test_seeing_a_movie_again_finishes_it_again(lisa):
    await play(lisa, "2026-03-01T20:00")
    await play(lisa, "2026-05-01T20:00")
    assert await entries(lisa) == [("2026-03-01", "Heat", True), ("2026-05-01", "Heat", True)]


async def test_plays_that_are_left_out_still_count_towards_finishing(lisa):
    for day in range(1, 7):
        await play(lisa, f"2026-03-0{day}T20:00", 9, watched=0)
    await play(lisa, "2026-03-07T20:00", 9)
    assert await entries(lisa) == [("2026-03-07", "Heat", True)]
    assert (await diary(lisa))["entries"][0]["seconds"] == 9 * 60


async def test_without_a_runtime_the_play_decides(lisa):
    await play(lisa, "2026-03-01T20:00", 40, of=None)
    await play(lisa, "2026-03-02T20:00", 40, of=0, watched=0, percent_complete=0)
    found = (await diary(lisa))["entries"]
    assert [(e["finished"], e["stopped_at"]) for e in found] == [(True, None), (False, 0)]


async def test_imported_plays_are_in_it(lisa):
    """As the import writes them, with and without the runtime from Emby."""
    imported = {"session_key": "playback-reporting"}
    await play(lisa, "2020-03-01T20:00", **imported)
    await play(lisa, "2020-03-02T20:00", item="gone", name="Gone", of=0, watched=0, percent_complete=None, year=None, **imported)
    assert await entries(lisa) == [("2020-03-01", "Heat", True), ("2020-03-02", "Gone", False)]
    assert (await diary(lisa))["entries"][1]["stopped_at"] == 0


async def test_versions_of_a_movie_are_one_title(lisa):
    await lisa._test_db.executemany(
        "INSERT INTO movie_identity VALUES (?, ?, 1995, 'tmdb:949', 'heat-4k', 'emby', '', ?)",
        [("heat", "Heat", 0), ("heat-4k", "Heat (4K)", 1)])
    await play(lisa, "2026-03-01T20:00", 50, watched=0)
    await play(lisa, "2026-03-02T20:00", 70, item="heat-4k", name="Heat (4K)")
    assert (await diary(lisa))["titles"] == [{"id": "heat-4k", "name": "Heat (4K)", "year": 1995, "type": "Movie"}]
    assert [done for *_, done in await entries(lisa)] == [False, True]


async def episode(client, at, number, minutes=45, season=1, series="Lost", series_id="lost", **fields):  # noqa: F811
    item = fields.pop("item", f"{series_id}-{season}-{number}")
    fields = {"name": f"Part {number}", "of": 45, "year": 2004, **fields}
    await play(client, at, minutes, item, item_type="Episode", series_name=series, series_id=series_id,
               season_number=season, episode_number=number, **fields)


async def test_the_episodes_of_a_day_are_one_entry(lisa):
    await episode(lisa, "2026-03-01T20:00", 3)
    await episode(lisa, "2026-03-01T20:50", 4)
    await episode(lisa, "2026-03-01T21:40", 5, 20, watched=0, percent_complete=44.4)
    await episode(lisa, "2026-03-02T20:00", 5)
    found = await diary(lisa)
    assert found["titles"] == [{"id": "lost", "name": "Lost", "year": None, "type": "Series"}]
    first, second = found["entries"]
    assert (first["time"], first["seconds"], first["finished"]) == ("20:00", 110 * 60, True)
    assert first["episodes"] == [
        {"season": 1, "number": 3, "name": "Part 3", "time": "20:00", "time_is_end": False, "finished": True, "stopped_at": None},
        {"season": 1, "number": 4, "name": "Part 4", "time": "20:50", "time_is_end": False, "finished": True, "stopped_at": None},
        {"season": 1, "number": 5, "name": "Part 5", "time": "21:40", "time_is_end": False, "finished": False, "stopped_at": 44.4},
    ]
    assert [e["number"] for e in second["episodes"]] == [5]


async def test_an_episode_with_a_break_is_listed_once(lisa):
    await episode(lisa, "2026-03-01T20:00", 1, 20, watched=0)
    await episode(lisa, "2026-03-01T21:00", 1, 25)
    [entry] = (await diary(lisa))["entries"]
    assert [(e["time"], e["finished"], e["stopped_at"]) for e in entry["episodes"]] == [("20:00", True, None)]


async def test_a_series_with_several_ids_and_names_is_one_title(lisa):
    await lisa._test_db.execute("INSERT INTO series_identity VALUES ('lost', 'Lost', 'Lost (2004)')")
    await episode(lisa, "2026-03-01T20:00", 1, 20, watched=0)
    await episode(lisa, "2026-03-02T20:00", 1, 25, series="Lost (2004)", series_id="new")
    assert [title["name"] for title in (await diary(lisa))["titles"]] == ["Lost (2004)"]
    # The same episode, so both evenings count towards finishing it
    assert [done for *_, done in await entries(lisa)] == [False, True]
    assert (await diary(lisa))["titles"][0]["id"] == "new"


async def test_episodes_without_a_number_are_told_apart_by_their_id(lisa):
    await episode(lisa, "2026-03-01T20:00", None, 20, item="a", name="Special A")
    await episode(lisa, "2026-03-01T21:00", None, 20, item="b", name="Special B")
    [entry] = (await diary(lisa))["entries"]
    assert [(e["season"], e["number"], e["name"], e["finished"]) for e in entry["episodes"]] == [
        (1, None, "Special A", False), (1, None, "Special B", False)]


async def test_episodes_without_a_series_are_titles_of_their_own(lisa):
    await episode(lisa, "2026-03-01T20:00", 1, series=None, series_id=None, item="a", name="Pilot")
    await episode(lisa, "2026-03-01T21:00", 1, series="", series_id="", item="b", name="Other pilot")
    found = await diary(lisa)
    assert [(t["id"], t["name"], t["type"]) for t in found["titles"]] == [("a", "Pilot", "Episode"), ("b", "Other pilot", "Episode")]
    assert [e["episodes"] for e in found["entries"]] == [[], []]


async def test_music_and_live_tv_are_not_in_it(lisa):
    for item_type in ("Audio", "AudioBook", "TvChannel", None):
        await play(lisa, "2026-03-01T20:00", item_type=item_type)
    assert await entries(lisa) == []


async def test_what_is_playing_is_not_in_it_yet(lisa):
    await play(lisa, "2026-03-01T20:00")
    await play(lisa, "2026-03-02T20:00", 30, watched=0)
    lisa._test_app.state.state_tracker = tracker = SessionStateTracker()
    tracker.update_session("tv", {"session_key": "tv", "user_id": "lisa", "item_id": "heat"})
    tracker.get_session("tv")["history_id"] = 2
    assert [day for day, *_ in await entries(lisa)] == ["2026-03-01"]
    tracker.remove_session("tv")
    assert [day for day, *_ in await entries(lisa)] == ["2026-03-01", "2026-03-02"]


async def test_the_answer_is_remembered_until_the_database_changes(lisa, monkeypatch):
    asked = []
    query = diary_db.get_diary
    monkeypatch.setattr(diary_db, "get_diary", lambda *args: asked.append(args) or query(*args))
    await play(lisa, "2026-03-01T20:00")
    # Someone else who is watching does not matter
    lisa._test_app.state.state_tracker = tracker = SessionStateTracker()
    tracker.update_session("tv", {"session_key": "tv", "user_id": "ben", "item_id": "heat"})
    tracker.get_session("tv")["history_id"] = 77
    assert await diary(lisa) == await diary(lisa) and len(asked) == 1
    await play(lisa, "2026-03-02T20:00")
    assert len((await diary(lisa))["entries"]) == 2


async def test_only_the_person_and_admins_open_a_diary(client):  # noqa: F811
    await play(client, "2026-03-01T20:00")
    assert len((await diary(client))["entries"]) == 1  # as an admin
    assert (await client.get("/users/lisa/diary")).status_code == 200
    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "ben", "Ben"))
    for path in ("/users/lisa/diary", "/api/users/lisa/diary"):
        assert (await client.get(path)).status_code == 403
    assert (await diary(client, "ben"))["entries"] == []


async def test_the_navigation_leads_to_the_own_diary(client):  # noqa: F811
    page = await client.get("/diary")  # with the local admin password, which has none
    assert page.status_code == 200 and "data-user=" not in page.text
    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "lisa", "Lisa"))
    page = (await client.get("/diary")).text
    assert 'data-user="lisa"' in page
    links = re.findall(r'<li><a href="([^"]+)"', page)
    assert links[:2] == ["/", "/diary"]


CHOICE = re.compile(r'href="/users/([^"/]+)/diary"')


async def add_user(client, user_id, name):  # noqa: F811
    await _create_viewer_session(client._test_db, user_id, name)


def heading(page: str) -> str:
    """Without the markup, and with the title of the browser tab if that says something else."""
    title, h1 = (re.search(pattern, page, re.S)[1] for pattern in ("<title>(.*?)</title>", "<h1[^>]*>(.*?)</h1>"))
    text = " ".join(re.sub("<[^>]*>", "", h1).split())
    assert title == f"{text} — Empulse"
    return text


async def test_the_local_admin_chooses_among_everyone_with_a_diary(client):  # noqa: F811
    for user_id, name in (("lisa", "lisa"), ("ben", "Ben"), ("tom", "Tom"), ("mia", "Mia"), ("zoe", "Zoe")):
        await add_user(client, user_id, name)
    await play(client, "2026-03-01T20:00", user="ben")
    await play(client, "2026-03-02T20:00", user="ben")
    await play(client, "2026-03-01T20:00", user="lisa", watched=0)
    await play(client, "2026-03-01T20:00", 6, item="short", of=7, user="zoe")
    # Short plays that finish a title only together
    await add_user(client, "eva", "Eva")
    await play(client, "2026-03-01T20:00", 5, item="short", of=9, watched=0, user="eva")
    await play(client, "2026-03-01T21:00", 4, item="short", of=9, user="eva")
    # Neither a wrong click nor its end nor music makes a diary
    await play(client, "2026-03-01T20:00", 3, watched=0, user="tom")
    await play(client, "2026-03-02T20:00", 3, user="tom")
    await play(client, "2026-03-01T20:00", item_type="Audio", user="mia")
    page = (await client.get("/diary")).text
    assert CHOICE.findall(page) == ["ben", "eva", "lisa", "zoe"]
    assert all(name in page for name in ("Ben", "lisa", "Zoe"))
    for user_id in ("ben", "eva", "lisa", "zoe"):
        assert (await diary(client, user_id))["entries"]


async def test_a_play_that_has_not_ended_is_no_choice_yet(client):  # noqa: F811
    await add_user(client, "ben", "Ben")
    await play(client, "2026-03-01T20:00", user="ben")
    client._test_app.state.state_tracker = tracker = SessionStateTracker()
    tracker.update_session("tv", {"session_key": "tv", "user_id": "ben", "item_id": "heat"})
    tracker.get_session("tv")["history_id"] = 1
    assert CHOICE.findall((await client.get("/diary")).text) == []
    tracker.remove_session("tv")
    assert CHOICE.findall((await client.get("/diary")).text) == ["ben"]


async def test_without_any_diary_the_choice_says_that_nothing_was_watched(client):  # noqa: F811
    assert "Nothing watched yet." in (await client.get("/diary")).text


async def test_only_the_diary_of_someone_else_names_the_person(client):  # noqa: F811
    await add_user(client, "ben", "Ben & Co")
    assert heading((await client.get("/users/ben/diary")).text) == "Diary of Ben &amp; Co"
    assert heading((await client.get("/users/nobody/diary")).text) == "Diary of Unknown"
    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "ben", "Ben & Co"))
    for path in ("/diary", "/users/ben/diary"):
        page = (await client.get(path)).text
        assert heading(page) == "Diary"
        assert not CHOICE.findall(page)


async def test_the_user_page_leads_to_the_diary(client):  # noqa: F811
    token = await _create_viewer_session(client._test_db, "lisa", "Lisa")
    assert CHOICE.findall((await client.get("/users/lisa")).text) == ["lisa"]  # as an admin
    client.cookies.set(COOKIE_NAME, token)
    assert CHOICE.findall((await client.get("/users/lisa")).text) == ["lisa"]


async def test_linked_users_are_one_choice_and_their_diary_is_their_own(two):  # noqa: F811
    async with two() as (admin, ben):
        await add_play("s2-43", "s2-ben", 1, duration_seconds=1200)
        await add_play("42", "ann", 2, duration_seconds=1800, watched=1)
        await assign_plays()
        assert sorted(CHOICE.findall((await admin.get("/diary")).text)) == ["ann", "s2-ben"]
        await link(admin, "ann", "s2-ben")
        assert CHOICE.findall((await admin.get("/diary")).text) == ["ann"]
        assert heading((await admin.get("/users/s2-ben/diary")).text) == "Diary of Ann"
        assert heading((await ben.get("/users/ann/diary")).text) == "Diary"


async def test_the_choice_tells_people_of_the_same_name_apart(two):  # noqa: F811
    async with two() as (admin, _):
        await get_db().execute("UPDATE users SET username = 'Ben'")
        await add_play("s2-43", "s2-ben", 1, duration_seconds=1200)
        await add_play("42", "ann", 2, duration_seconds=1800, watched=1)
        rows = re.findall("<tr>(.*?)</tr>", (await admin.get("/diary")).text, re.S)
        assert [(CHOICE.findall(row), [name for name in ("Cinema North", "Cinema South") if name in row]) for row in rows[1:]] == [
            (["ann"], ["Cinema North"]), (["s2-ben"], ["Cinema South"])]


async def test_linked_users_have_one_diary_whatever_server_is_chosen(two):  # noqa: F811
    async with two() as (admin, ben):
        await identified("42", "s2-43")
        await add_play("s2-43", "s2-ben", 1, duration_seconds=1200)
        await add_play("42", "ann", 2, duration_seconds=1800, watched=1)
        await add_play("77", "ann", 3, item_name="Only there")
        await assign_plays()
        assert await entries_of(ben, "s2-ben") == [("2026-01-01", "s2-43", False)]
        await link(admin, "ann", "s2-ben")
        # Both evenings together are half of it
        both = [("2026-01-01", "42", False), ("2026-01-02", "42", True), ("2026-01-03", "77", False)]
        assert await entries_of(ben, "s2-ben") == await entries_of(admin, "ann") == both
        await choose(ben, "Cinema South")
        assert await entries_of(ben, "s2-ben") == both
        assert not SELECTOR.search((await ben.get("/diary")).text)
        # Without her user, North is closed to Ben: the titles stay, without an ID to link to
        await remove("ann")
        assert await entries_of(ben, "s2-ben") == [
            ("2026-01-01", "s2-43", False), ("2026-01-02", "s2-43", True), ("2026-01-03", None, False)]
        assert (await entries_of(admin, "ann"))[-1] == ("2026-01-03", "77", False)


async def test_a_series_leads_to_an_id_the_person_may_open(two):  # noqa: F811
    async with two() as (admin, ben):
        show = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show"}
        await add_play("s2-71", "s2-ben", 1, series_id="s2-61", **show)
        await add_play("70", "ann", 2, series_id="60", **show)
        await add_play("s2-71", "s2-ben", 3, series_id="", **show)
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        assert {item_id for _, item_id, _ in await entries_of(ben, "s2-ben")} == {"60"}
        await remove("ann")
        assert {item_id for _, item_id, _ in await entries_of(ben, "s2-ben")} == {"s2-61"}


async def entries_of(browser, user):
    """Day, ID of the title and whether it was finished."""
    found = await diary(browser, user)
    return [(e["day"], found["titles"][e["title"]]["id"], e["finished"]) for e in found["entries"]]


async def test_the_diary_opens_while_emby_is_down(embys, two):  # noqa: F811
    async with two() as (_, ben):
        await add_play("s2-43", "s2-ben", 2)
        embys["North"].is_down = embys["South"].is_down = True
        assert (await ben.get("/diary")).status_code == 200
        assert len(await entries_of(ben, "s2-ben")) == 1


async def test_a_missing_poster_can_be_told_from_one_that_is_there(two):  # noqa: F811
    async with two() as (admin, ben):
        assert (await ben.get("/api/img/s2-43?placeholder=0")).status_code == 200
        admin.app.state.connections.clients[1].get_item_image = no_image
        assert (await ben.get("/api/img/s2-99?placeholder=0")).status_code == 404
        assert (await ben.get("/api/img/s2-99")).status_code == 200


async def no_image(*args, **kwargs):
    return None


def of_series(item_id, series_id, name="Show"):
    """An episode as Emby lists it."""
    return {"Id": item_id, "Name": f"Part {item_id}", "Type": "Episode", "SeriesId": series_id, "SeriesName": name}


def mark(emby, user, *item_ids):
    """Marked as played in this Emby."""
    emby.user_data[user] = {item_id: {"Played": True, "LastPlayedDate": "2024-01-01T00:00:00Z"} for item_id in item_ids}


async def seen(browser, user):
    """ID, name and type of what is seen according to Emby."""
    answer = await browser.get(f"/api/users/{user}/diary/seen")
    assert answer.status_code == 200
    return [(title["id"], title["name"], title["type"]) for title in answer.json()["titles"]]


async def test_what_only_emby_has_marked_as_played_is_seen_according_to_emby(embys, two):  # noqa: F811
    south = embys["South"]
    south.items += [movie("50", "7", "", "Zodiac"), movie("51", "8", "", "Alien"), of_series("71", "61"), of_series("72", "61"),
                    of_series("73", None, None), {"Id": "80", "Name": "Song", "Type": "Audio"}]
    mark(south, "ben", "50", "71", "72", "73", "80")
    south.user_data["ben"]["51"] = {"Played": False, "PlaybackPositionTicks": 5, "LastPlayedDate": "2024-01-01T00:00:00Z"}
    async with two() as (admin, ben):
        expected = [("s2-73", "Part 73", "Episode"), ("s2-61", "Show", "Series"), ("s2-50", "Zodiac", "Movie")]
        assert await seen(ben, "s2-ben") == await seen(admin, "s2-ben") == expected
        years = [title["year"] for title in (await ben.get("/api/users/s2-ben/diary/seen")).json()["titles"]]
        assert years == [None, None, 2020]
        assert await seen(admin, "ann") == []
        assert await entries_of(ben, "s2-ben") == []


async def test_a_title_of_the_diary_is_not_seen_according_to_emby_too(embys, two):  # noqa: F811
    south = embys["South"]
    south.items += [movie("44", "5", "", "Film (4K)"), movie("50", "7", "", "Zodiac"), of_series("71", "61"), of_series("72", "62", "Other")]
    mark(south, "ben", "44", "50", "71", "72")
    async with two() as (_, ben):
        await identified("s2-43", "s2-44")
        everything = [("s2-44", "Film (4K)", "Movie"), ("s2-62", "Other", "Series"), ("s2-61", "Show", "Series"), ("s2-50", "Zodiac", "Movie")]
        assert await seen(ben, "s2-ben") == everything
        await add_play("s2-43", "s2-ben", 1)  # another version
        # The same series under an ID and a name it had before
        await get_db().execute("INSERT INTO series_identity VALUES ('s2-9', 'Old show', 'Show')")
        await add_play("s2-70", "s2-ben", 2, item_type="Episode", item_name="Pilot", series_name="Old show", series_id="s2-9")
        # Too short for the diary, so only Emby knows that it was seen
        await add_play("s2-50", "s2-ben", 3, item_name="Zodiac", duration_seconds=60)
        assert await seen(ben, "s2-ben") == [everything[1], everything[3]]


async def test_every_server_of_linked_users_is_asked_and_no_other(embys, two):  # noqa: F811
    embys["North"].items += [movie("52", "9", "", "Only North"), of_series("70", "60")]
    embys["South"].items += [of_series("71", "61")]
    mark(embys["North"], "ann", "42", "52", "70")
    mark(embys["South"], "ben", "43", "71")
    async with two() as (admin, ben):
        await identified("42", "s2-43")
        own = [("s2-43", "Film", "Movie"), ("s2-61", "Show", "Series")]
        assert await seen(ben, "s2-ben") == own
        assert (await ben.get("/api/users/ann/diary/seen")).status_code == 403
        await link(admin, "ann", "s2-ben")
        both = await seen(ben, "s2-ben")
        assert [name for _, name, _ in both] == ["Film", "Only North", "Show"]  # each once
        await choose(ben, "Cinema South")
        assert await seen(ben, "s2-ben") == both
        # Without her user, North is closed to Ben
        await remove("ann")
        assert await seen(ben, "s2-ben") == own


async def test_without_an_answer_from_emby_only_these_titles_are_missing(embys, two):  # noqa: F811
    embys["North"].items.append(movie("52", "9", "", "Only North"))
    embys["South"].items.append(movie("50", "7", "", "Only South"))
    mark(embys["North"], "ann", "52")
    mark(embys["South"], "ben", "50")
    async with two() as (admin, ben):
        await link(admin, "ann", "s2-ben")
        await add_play("s2-43", "s2-ben", 1)
        embys["North"].is_down = True
        assert await seen(ben, "s2-ben") == [("s2-50", "Only South", "Movie")]
        # Asked again once it is back
        embys["North"].is_down = False
        assert [name for _, name, _ in await seen(ben, "s2-ben")] == ["Only North", "Only South"]


async def test_the_diary_is_there_while_every_emby_is_down(embys, two):  # noqa: F811
    async with two() as (_, ben):
        await add_play("s2-43", "s2-ben", 1)
        embys["North"].is_down = embys["South"].is_down = True
        # Not late, or the page would ask again and again
        assert (await ben.get("/api/users/s2-ben/diary/seen")).json() == {"titles": [], "is_late": False}
        assert len(await entries_of(ben, "s2-ben")) == 1


async def test_a_slow_emby_holds_nothing_up(embys, two, monkeypatch):  # noqa: F811
    embys["North"].items.append(movie("52", "9", "", "Only North"))
    embys["South"].items.append(movie("50", "7", "", "Only South"))
    mark(embys["North"], "ann", "52")
    mark(embys["South"], "ben", "50")
    async with two() as (admin, ben):
        await link(admin, "ann", "s2-ben")
        await add_play("s2-43", "s2-ben", 1)
        north, answers = admin.app.state.connections.clients[0], asyncio.Event()
        ask = north.get_items_marked_as_played

        async def slowly(user_id):
            await answers.wait()
            return await ask(user_id)
        monkeypatch.setattr(north, "get_items_marked_as_played", slowly)
        monkeypatch.setattr(diary_web, "SEEN_WAIT_SECONDS", 0.05)
        assert await seen(ben, "s2-ben") == [("s2-50", "Only South", "Movie")]
        assert (await ben.get("/api/users/s2-ben/diary/seen")).json()["is_late"]
        assert len(await entries_of(ben, "s2-ben")) == 1
        # The late answer is there for the next time
        answers.set()

        async def both_are_there():
            return len(await seen(ben, "s2-ben")) == 2
        await until(both_are_there)
        assert not (await ben.get("/api/users/s2-ben/diary/seen")).json()["is_late"]


async def test_the_answer_of_emby_is_kept_for_a_short_time(embys, two):  # noqa: F811
    embys["South"].items.append(movie("50", "7", "", "Zodiac"))
    mark(embys["South"], "ben", "50")
    async with two() as (_, ben):
        assert len(await seen(ben, "s2-ben")) == 1
        embys["South"].is_down = True
        assert len(await seen(ben, "s2-ben")) == 1
        # But a play is in the diary at once
        await add_play("s2-50", "s2-ben", 1, item_name="Zodiac")
        assert await seen(ben, "s2-ben") == []


SHOW = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show"}


@pytest.fixture
def often(monkeypatch):
    """The background syncs run all the time instead of every hour."""
    monkeypatch.setattr("empulse.web.rate_limit.api_limiter.limit", 100_000)
    for interval in ("SYNC_INTERVAL", "RETRY_INTERVAL"):
        monkeypatch.setattr(f"empulse.identity_sync.{interval}", 0.01)


async def shown_id(browser, user):
    """The ID that poster and details of the only title use."""
    [title] = (await diary(browser, user))["titles"]
    return title["id"]


def leads_to(browser, user, expected):
    async def condition():
        return await shown_id(browser, user) == expected
    return until(condition)


async def test_a_series_that_was_added_again_leads_to_its_new_id(embys, two, often):  # noqa: F811
    async with two() as (_, ben):
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW)  # Emby has it as 61, which nobody played
        await leads_to(ben, "s2-ben", "s2-61")
        [play] = await get_db().execute_fetchall("SELECT series_id FROM history WHERE item_id = 's2-71'")
        assert play["series_id"] == "s2-59"


async def test_a_series_that_someone_else_played_since_leads_to_its_new_id(embys, two, often):  # noqa: F811
    embys["South"].users.append("eve")
    async with two() as (admin, ben):
        await synced("s2-eve")
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW)
        await add_play("s2-72", "s2-eve", 2, series_id="s2-61", **SHOW)
        await leads_to(ben, "s2-ben", "s2-61")
        assert await shown_id(admin, "s2-eve") == "s2-61"


async def test_a_series_added_again_is_found_under_its_current_name(embys, two, often):  # noqa: F811
    async with two() as (_, ben):
        await get_db().execute("INSERT INTO series_identity VALUES ('s2-59', 'Old show', 'Show')")
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW | {"series_name": "Old show"})
        await leads_to(ben, "s2-ben", "s2-61")


async def test_two_series_of_the_same_name_leave_the_placeholder(embys, two, often):  # noqa: F811
    south = embys["South"]
    async with two() as (_, ben):
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW)
        await leads_to(ben, "s2-ben", "s2-61")
        south.items.append(series("62", "Show", "Another"))
        await leads_to(ben, "s2-ben", "s2-59")
        south.items.pop()
        await leads_to(ben, "s2-ben", "s2-61")
        south.items = [series("61", "show", "Only almost the same name")]
        await leads_to(ben, "s2-ben", "s2-59")


async def test_a_series_that_is_still_in_emby_keeps_its_id(embys, two, often):  # noqa: F811
    south = embys["South"]
    async with two() as (_, ben):
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW)
        await leads_to(ben, "s2-ben", "s2-61")
        south.items.append(series("59", "Show", "Back from a backup"))
        await leads_to(ben, "s2-ben", "s2-59")


async def play_removed_series():
    """Ann and Ben each played one that was added to their server again, as 60 and s2-61."""
    await add_play("70", "ann", 1, series_id="58", **SHOW)
    await add_play("s2-71", "s2-ben", 2, series_id="s2-59", **SHOW)


async def test_a_found_series_stays_while_its_server_is_down_or_disconnected(embys, start, often):  # noqa: F811
    north, south = embys["North"], embys["South"]

    async def found_again(admin, item_id):
        """North goes on, which shows that a sync has run."""
        north.items = [series(item_id, "Show", "Added once more")]
        await leads_to(admin, "ann", item_id)

    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await play_removed_series()
        await leads_to(admin, "s2-ben", "s2-61")
        south.is_down = True
        await found_again(admin, "65")
        assert await shown_id(admin, "s2-ben") == "s2-61"
        north.is_down = True
        assert await shown_id(admin, "ann") == "65"
        north.is_down = False
    async with start("North") as admin:
        await found_again(admin, "66")
        assert await shown_id(admin, "s2-ben") == "s2-61"


async def test_a_server_without_any_series_is_still_starting(embys, two, often):  # noqa: F811
    north, south = embys["North"], embys["South"]
    async with two() as (admin, ben):
        await play_removed_series()
        await leads_to(ben, "s2-ben", "s2-61")
        south.items = []
        north.items = [series("65", "Show", "Added once more")]
        await leads_to(admin, "ann", "65")
        assert await shown_id(ben, "s2-ben") == "s2-61"


async def test_a_series_added_again_on_a_closed_server_has_no_id(embys, two, often):  # noqa: F811
    async with two() as (admin, ben):
        await play_removed_series()
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        await get_db().execute("DELETE FROM history WHERE user_id = 's2-ben'")
        await get_db().commit()
        await leads_to(ben, "s2-ben", "60")
        await remove("ann")
        assert await shown_id(ben, "s2-ben") is None
        assert await shown_id(admin, "ann") == "60"


async def test_only_the_id_of_a_title_changes(embys, two, often):  # noqa: F811
    async with two() as (_, ben):
        embys["South"].items = []
        await add_play("s2-71", "s2-ben", 1, series_id="s2-59", **SHOW)
        before = await diary(ben, "s2-ben")
        plays = [tuple(row) for row in await get_db().execute_fetchall("SELECT * FROM history")]
        embys["South"].items = [series("61", "Show", "Added again")]
        await leads_to(ben, "s2-ben", "s2-61")
        before["titles"][0]["id"] = "s2-61"
        assert await diary(ben, "s2-ben") == before
        assert [tuple(row) for row in await get_db().execute_fetchall("SELECT * FROM history")] == plays
