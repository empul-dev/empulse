"""The pages of users and libraries lead to the titles and users they show, with numbers that match."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from empulse.db import history as history_db, stats as stats_db
from empulse.models import HistoryRecord
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web import router
from empulse.web.router import EmbyStatus
from tests.test_web import client  # noqa: F401


async def play(db, number: int, **values) -> None:
    started = datetime.now(timezone.utc) - timedelta(days=1, hours=number)
    await history_db.insert_history(db, {
        "session_key": f"k{number}", "user_id": "u1", "user_name": "Mia", "client": "Emby Web", "item_type": "Movie",
        "started_at": started.isoformat(), "stopped_at": (started + timedelta(hours=1)).isoformat(),
        "duration_seconds": 3600, **values,
    })


async def test_most_watched_lead_to_their_pages(client):  # noqa: F811
    db = client._test_db
    await play(db, 1, item_id="m1", item_name="Prey")
    await play(db, 2, item_id="e1", item_name="Pilot", item_type="Episode", series_name="Law & Order #1", series_id="s1")

    series = 'href="/item/s1?type=series&amp;name=Law%20%26%20Order%20%231"'
    user_page = (await client.get("/users/u1")).text
    assert 'class="user-watched-item" href="/item/m1"' in user_page
    assert f'class="user-watched-item" {series}' in user_page
    movies, shows = [(await client.get(f"/libraries/{kind}")).text for kind in ("Movie", "Episode")]
    assert 'class="user-watched-item" href="/item/m1"' in movies
    assert f'class="user-watched-item" {series}' in shows
    assert "1 play ·</span> <span>1 user<" in movies
    for page in (user_page, movies, shows):
        assert "Last 30 days" in page


async def test_episode_without_a_series(client):  # noqa: F811
    db = client._test_db
    await play(db, 1, item_id="e1", item_name="Special", item_type="Episode")

    page = (await client.get("/libraries/Episode")).text
    assert 'title="Special"' in page and 'href="/item/e1"' in page
    assert 'class="item-user-name"' in (await client.get("/item/e1")).text  # who played it


async def test_episode_that_got_its_series_after_the_play(client, monkeypatch):  # noqa: F811
    await play(client._test_db, 1, item_id="e1", item_name="Special", item_type="Episode")

    async def load(*args, **kwargs):
        return {"Id": "e1", "Name": "Special", "Type": "Episode", "SeriesName": "Zoo", "SeriesId": "s1"}, EmbyStatus.OK

    monkeypatch.setattr(router, "_load_item", load)
    assert 'class="item-user-name"' in (await client.get("/item/e1")).text


async def test_episode_named_like_a_series(db):
    await play(db, 1, item_id="a1", item_name="Pilot", item_type="Episode")
    await play(db, 2, item_id="b1", item_name="One", item_type="Episode", series_name="Pilot", series_id="s1")

    for rows in (
        await stats_db.get_library_top_items(db, EVERYONE, "Episode", Period.last(30)),
        await stats_db.get_user_most_watched(db, EVERYONE, "u1", Period.last(30)),
    ):
        assert {(row["series_name"], row["poster_id"], row["plays"]) for row in rows} == {(None, "a1", 1), ("Pilot", "s1", 1)}


async def test_series_without_id_leads_to_an_open_server(db):
    # In the order of their IDs and of their plays, the one on the closed server comes first
    await play(db, 1, item_id="a1", item_name="One", item_type="Episode", series_name="Zoo")
    await play(db, 2, item_id="s2-b1", item_name="One", item_type="Episode", series_name="Zoo", user_id="s2-u1")

    linked = PlayScope(("u1", "s2-u1"), gone_ids=("u1",))
    [shows] = await stats_db.get_library_top_items(db, linked, "Episode", Period.last(30))
    assert (shows["poster_id"], shows["plays"]) == ("s2-b1", 2)


async def test_last_played_counts_short_plays(db):
    await play(db, 1, item_id="m1", item_name="Prey", duration_seconds=60)
    stats = await stats_db.get_user_stats(db, "u1")
    assert stats["total_plays"] == 0 and stats["last_play"]


@pytest.mark.parametrize("transcode, video, audio", [
    ({"is_video_direct": False, "is_audio_direct": True}, "Unknown", "640 kbps"),
    ({"is_video_direct": True, "is_audio_direct": False}, "20000 kbps", "Unknown"),
    ({"is_video_direct": False, "video_bitrate": 4000000, "is_audio_direct": False, "audio_bitrate": 192000}, "4000 kbps", "192 kbps"),
    ({"is_video_direct": None, "video_codec": "h264"}, "20000 kbps", "640 kbps"),
    # For what it passes on, Emby 4.10 only estimates the bitrate
    ({"is_video_direct": True, "video_bitrate": 40000000, "is_audio_direct": True, "audio_bitrate": 192000}, "20000 kbps", "640 kbps"),
    ({}, "20000 kbps", "640 kbps"),
])
async def test_bitrate_of_a_converted_stream(client, transcode, video, audio):  # noqa: F811
    db = client._test_db
    await play(db, 1, item_id="m1", item_name="Prey", stream_info=json.dumps({
        "video": {"codec": "hevc", "bitrate": 20000000}, "audio": {"codec": "ac3", "bitrate": 640000}, "transcode": transcode}))
    [row] = await history_db.get_history(db, EVERYONE)
    page = (await client.get(f"/api/history-detail/{row['id']}")).text
    sent = [line.split(">", 1)[1].split("<")[0] for line in page.splitlines() if 'class="ds-dst"' in line and ("kbps" in line or "Unknown" in line)]
    assert sent == [video, audio]


async def test_only_known_libraries_have_a_page(client):  # noqa: F811
    assert (await client.get("/libraries/Audio")).status_code == 200
    assert (await client.get("/libraries/Nope")).status_code == 404


async def test_duration_ranks_libraries_and_platforms(client):  # noqa: F811
    db = client._test_db
    for number in range(3):
        await play(db, number, item_id="m1", item_name="Short", client="Phone")
    await play(db, 3, item_id="e1", item_name="Long", item_type="Episode", series_name="Long", client="TV", duration_seconds=36000)

    period = Period.last(30)
    for metric, first in (("plays", ("Movie", "Phone")), ("duration", ("Episode", "TV"))):
        libraries = await stats_db.get_most_active_libraries(db, EVERYONE, period, metric=metric)
        platforms = await stats_db.get_most_active_platforms(db, EVERYONE, period, metric=metric)
        assert (libraries[0]["item_type"], platforms[0]["client"]) == first
    cards = (await client.get("/api/stats-cards?metric=duration")).text
    assert '<span class="stat-list-value">10h 0m</span>' in cards
    assert '<span class="stat-card-label">plays</span>' not in cards
    assert 'data-href="/libraries/Movie"' in cards


async def test_user_plays_by_type_have_a_duration(db):
    await play(db, 1, item_id="m1", item_name="Prey")
    [movies] = await stats_db.get_user_plays_by_type(db, "u1", Period.last(30))
    assert movies["total_duration"] == 3600


async def test_history_sorts_episodes_by_series(db):
    await play(db, 1, item_id="e2", item_name="Aardvark", item_type="Episode", series_name="Zoo", season_number=1, episode_number=2)
    await play(db, 2, item_id="e1", item_name="Zebra", item_type="Episode", series_name="Zoo", season_number=1, episode_number=1)
    await play(db, 3, item_id="m1", item_name="Middle")

    await play(db, 4, item_id="e3", item_name="Extra", item_type="Episode", series_name="Yes")

    rows = await history_db.get_history(db, EVERYONE, sort_by="title", sort_order="asc")
    assert [HistoryRecord(**row).title_short for row in rows] == ["Middle", "Yes", "Zoo (S01 · E01)", "Zoo (S01 · E02)"]


def test_platform_of_a_tv_with_its_own_name():
    def platform(app: str, device: str) -> str:
        return HistoryRecord(id=1, session_key="k", client=app, device_name=device).platform_name

    assert platform("Emby for LG", "Living room") == "webOS"
    assert platform("Emby for Samsung", "Kitchen") == "Tizen"
    assert platform("Emby", "LGwebOSTV") == "webOS"
    assert platform("Emby Web", "Helga") == "Web"
