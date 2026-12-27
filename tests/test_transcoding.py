"""The page "Transcoding": what makes a server convert video, one card per transcode cause."""

import html
import json
import re
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from empulse.db import history as history_db
from empulse.db.transcoding import get_transcode_causes
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web.auth import COOKIE_NAME
from tests.test_linked_users import fill
from tests.test_web import _create_viewer_session, client  # noqa: F401

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
PERIOD = Period.last(30, "UTC", now=NOW)
CODEC, BITRATE, SUBTITLES = "VideoCodecNotSupported", "ContainerBitrateExceedsLimit", "SubtitleCodecNotSupported"

_number = count()


async def play(db, *reasons, plays=1, minutes=60, at=NOW, video=None, transcode=None, **fields):
    """Video transcodes, each an hour earlier than the one before."""
    details = {"is_video_direct": False, "is_audio_direct": True, "reasons": list(reasons), **(transcode or {})}
    for hours in range(plays):
        start = at - timedelta(hours=hours + 1)
        await history_db.insert_history(db, {
            "session_key": f"s{next(_number)}", "user_id": "ann", "user_name": "Ann", "client": "Emby Web",
            "device_name": "Laptop", "item_id": "heat", "item_name": "Heat", "item_type": "Movie", "year": 1995,
            "play_method": "Transcode", "started_at": start.isoformat(), "duration_seconds": minutes * 60,
            "stopped_at": (start + timedelta(minutes=minutes)).isoformat(),
            "stream_info": json.dumps({"video": video or {}, "transcode": details}), **fields,
        })


async def causes(db, scope=EVERYONE, period=PERIOD):
    return await get_transcode_causes(db, scope, period)


def cards(found):
    """What tells the causes apart, in the order of the page."""
    return [(cause.app, cause.devices, cause.reasons, cause.plays) for cause in found.causes]


async def test_counts_the_whole_time_of_video_transcodes_longest_first(db):
    await play(db, CODEC, plays=5, minutes=20, device_name="Kitchen")
    await play(db, CODEC, plays=3, minutes=120, device_name="Bedroom")
    await play(db, CODEC, plays=3, minutes=9, device_name="Too short")
    await play(db, CODEC, plays=3, at=NOW - timedelta(days=40), device_name="Too early")
    await play(db, CODEC, plays=3, transcode={"is_video_direct": True}, device_name="Remux")
    await play(db, CODEC, plays=3, play_method="DirectPlay", device_name="Direct")

    found = await causes(db)

    assert [(cause.devices, cause.plays, cause.seconds) for cause in found.causes] == [
        (("Bedroom",), 3, 6 * 3600), (("Kitchen",), 5, 100 * 60),
    ]
    assert found.seconds == 6 * 3600 + 100 * 60


async def test_one_cause_per_device_and_combination_of_reasons(db):
    await play(db, CODEC, plays=6, device_name="Kitchen")
    await play(db, BITRATE, CODEC, plays=5, device_name="Kitchen")
    await play(db, CODEC, BITRATE, CODEC, plays=1, device_name="Kitchen")  # the same in another order
    await play(db, CODEC, plays=4, device_name="Bedroom")

    assert cards(await causes(db)) == [
        ("Emby Web", ("Kitchen",), (BITRATE, CODEC), 6),
        ("Emby Web", ("Kitchen",), (CODEC,), 6),
        ("Emby Web", ("Bedroom",), (CODEC,), 4),
    ]


async def test_one_cause_for_an_app_from_three_devices(db):
    for device, plays in (("Ann's phone", 2), ("Ben's phone", 5), ("Zoe's phone", 1)):
        await play(db, BITRATE, plays=plays, client="Emby for iOS", device_name=device)
    await play(db, CODEC, plays=3, client="Emby for iOS", device_name="Ann's phone")  # another reason
    for device in ("Kitchen", "Bedroom"):
        await play(db, BITRATE, plays=3, client="Emby for Samsung", device_name=device, minutes=20)

    assert cards(await causes(db)) == [
        ("Emby for iOS", ("Ben's phone", "Ann's phone", "Zoe's phone"), (BITRATE,), 8),
        ("Emby for iOS", ("Ann's phone",), (CODEC,), 3),
        ("Emby for Samsung", ("Bedroom",), (BITRATE,), 3),
        ("Emby for Samsung", ("Kitchen",), (BITRATE,), 3),
    ]


async def test_devices_of_unknown_apps_stay_apart(db):
    for device in ("One", "Two", "Three"):
        await play(db, CODEC, plays=3, client=None, device_name=device)

    assert len((await causes(db)).causes) == 3


async def test_a_device_without_a_name_is_not_counted_as_one(db):
    for device in ("One", "Two", None):
        await play(db, CODEC, plays=3, device_name=device)
    assert {cause.devices for cause in (await causes(db)).causes} == {("One",), ("Two",), (None,)}

    await play(db, CODEC, plays=3, device_name="Three")
    assert [(len(cause.devices), cause.plays) for cause in (await causes(db)).causes] == [(3, 9), (1, 3)]


@pytest.mark.parametrize("reasons, shown", [
    (["ContainerNotSupported", CODEC, "AudioCodecNotSupported"], (CODEC,)),
    (["AudioBitrateNotSupported", SUBTITLES], (SUBTITLES,)),
    (["ContainerNotSupported", BITRATE], (BITRATE,)),  # that of the whole file, so not about the container
    (["AudioCodecNotSupported", "ContainerNotSupported"], ("AudioCodecNotSupported", "ContainerNotSupported")),
    # Says nothing about what failed
    (["DirectPlayError", "AudioCodecNotSupported"], ("AudioCodecNotSupported", "DirectPlayError")),
    (["DirectPlayError", "AudioCodecNotSupported", CODEC], ("DirectPlayError", CODEC)),
    ([], ()),
])
async def test_reasons_for_sound_and_container_only_count_without_one_for_the_picture(db, reasons, shown):
    await play(db, *reasons, plays=3)

    assert [cause.reasons for cause in (await causes(db)).causes] == [shown]


async def test_a_cause_needs_three_plays_and_the_others_are_counted(db):
    await play(db, CODEC, plays=3, device_name="Kitchen")
    await play(db, BITRATE, plays=2, minutes=600, device_name="Kitchen")
    await play(db, SUBTITLES, device_name="Bedroom")

    found = await causes(db)

    assert [cause.plays for cause in found.causes] == [3]
    assert found.other_plays == 3
    assert found.seconds == (3 + 20 + 1) * 3600


HEVC = {"codec": "HEVC", "bit_depth": 10, "profile": "Main 10", "video_range": "HDR 10", "width": 3840, "height": 1600, "bitrate": 18_000_000, "framerate": 59.9}
H264 = {"video_codec": "H264", "width": 1920, "height": 800, "video_bitrate": 5_000_000, "framerate": 30.0}


@pytest.mark.parametrize("reasons, video, transcode, facts", [
    ([CODEC], HEVC, H264, ("HEVC 10 bit → H264",)),
    ([CODEC], {"codec": "HEVC", "bit_depth": 8}, H264, ("HEVC → H264",)),
    (["VideoLevelNotSupported"], {"codec": "H264"}, H264, ("H264",)),
    (["VideoProfileNotSupported"], HEVC, H264, ("HEVC Main 10 → H264",)),
    (["VideoRangeTypeNotSupported"], HEVC, H264, ("HEVC HDR 10 → H264",)),
    (["VideoRangeTypeNotSupported"], {**HEVC, "video_range": "SDR"}, H264, ("HEVC → H264",)),  # also if Emby told none
    (["VideoResolutionNotSupported"], HEVC, H264, ("4K → 1080p",)),
    (["VideoFramerateNotSupported"], HEVC, H264, ("59.9 fps → 30 fps",)),
    (["VideoFramerateNotSupported"], {"framerate": 24.0}, {"framerate": 23.976}, ("24 fps",)),  # only recorded differently
    (["AudioBitrateNotSupported"], {}, {"audio_bitrate": 192_000}, ("to 192\u00a0kbps",)),
    ([BITRATE], HEVC, H264, ("files 18\u00a0Mbps, players get 5\u00a0Mbps",)),
    ([BITRATE, CODEC], HEVC, H264, ("files 18\u00a0Mbps, players get 5\u00a0Mbps", "HEVC 10 bit → H264")),
    ([CODEC, "VideoLevelNotSupported"], HEVC, H264, ("HEVC 10 bit → H264",)),
    ([SUBTITLES], HEVC, H264, ("video converted to show subtitles",)),
    (["ContainerNotSupported"], HEVC, {"container": "TS"}, ("to TS",)),
    # What the reason is about was not recorded, or there is none
    ([], HEVC, H264, ("HEVC 10 bit → H264", "4K → 1080p", "files 18\u00a0Mbps, players get 5\u00a0Mbps")),
    (["RefFramesNotSupported"], HEVC, {}, ("HEVC 10 bit", "4K", "files 18\u00a0Mbps")),
    # Details that are missing
    ([CODEC], {}, H264, ("to H264",)),
    ([CODEC], HEVC, {}, ("HEVC 10 bit",)),
    ([BITRATE], {}, H264, ("players get 5\u00a0Mbps",)),
    ([BITRATE], {}, {}, ()),
    ([], {}, {}, ()),
])
async def test_facts_are_about_the_reason(db, reasons, video, transcode, facts):
    await play(db, *reasons, plays=3, video=video, transcode=transcode)

    assert [cause.facts for cause in (await causes(db)).causes] == [facts]


async def test_facts_of_different_plays(db):
    for bitrate, codec in ((10, "HEVC"), (90, "HEVC"), (20, "AV1")):
        await play(db, BITRATE, CODEC, video={"codec": codec, "bitrate": bitrate * 10**6}, transcode=H264)
    # An imported play has no source, and one that lost its details only has the codec it got
    await play(db, BITRATE, CODEC, transcode={"video_codec": "H264", "video_bitrate": 9 * 10**6})

    assert [cause.facts for cause in (await causes(db)).causes] == [
        ("files 20\u00a0Mbps, players get 5\u00a0Mbps", "HEVC → H264, AV1 → H264"),
    ]


@pytest.mark.parametrize("stream_info", ["{broken", None, "[1]", '{"video": 1, "transcode": null}'])
async def test_plays_that_lost_their_details(db, stream_info):
    await play(db, plays=3, stream_info=stream_info, video_decision="Transcode", transcode_video_codec="h264")

    assert [(cause.reasons, cause.facts) for cause in (await causes(db)).causes] == [((), ("to H264",))]


async def test_linked_users_are_one_person_and_the_last_ten_plays_are_named(db):
    await fill(db)  # Ann and Kim on one server, Ben and Zoe on the other
    await db.execute("UPDATE users SET person_id = 'ann' WHERE emby_user_id IN ('ann', 's2-ben')")
    await db.execute("INSERT INTO series_identity VALUES ('s1', 'Show', 'Show (2020)')")
    episode = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show", "series_id": "s1", "season_number": 1, "episode_number": 1}
    await play(db, CODEC, plays=2, at=NOW - timedelta(hours=5), user_id="s2-ben", user_name="Ben", server_id=2)
    await play(db, CODEC, plays=11, at=NOW - timedelta(days=2), user_id="kim", user_name="Kim", server_id=1)
    await play(db, CODEC, user_id="ann", server_id=1, **episode)

    cause, = (await causes(db)).causes
    assert cause.users == (("Kim", 1), ("Ann", None))  # she watched on both servers
    assert [(play["user_name"], play["series_name"] or play["item_name"]) for play in cause.latest] == [
        ("Ann", "Show (2020)"), ("Ann", "Heat"), ("Ann", "Heat"), *[("Kim", "Heat")] * 7,
    ]

    only_south = await causes(db, PlayScope(server=2))
    assert (only_south.causes, only_south.other_plays, only_south.seconds) == ([], 2, 2 * 3600)


def visible_text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


async def test_the_page_lists_the_causes(client):  # noqa: F811
    now = datetime.now(UTC)
    db = client._test_db
    await play(db, BITRATE, plays=12, at=now, minutes=90, video=HEVC, transcode=H264)
    for device in ("One", "Two", "Three"):
        await play(db, at=now, client="Emby for iOS", device_name=device, minutes=20)
    await play(db, CODEC, at=now, device_name="Kitchen")

    page = (await client.get("/api/transcode-causes")).text
    text = visible_text(page)

    assert "20 h of video converted in the last 30 days" in text
    assert "Laptop Emby Web · Ann Bitrate exceeds limit · files 18 Mbps, players get 5 Mbps 18 h 12 plays" in text
    assert "Emby for iOS 3 devices · Ann Emby gave no reason 1 h 3 plays" in text
    assert text.index("Laptop") < text.index("Emby for iOS")
    assert text.endswith("1 more play with other causes")
    # The plays open with a real button, which says what it opens and whether it is open
    controls = re.findall(r'<button[^>]* aria-expanded="false" aria-controls="([^"]+)"', page)
    assert len(controls) == 2
    lists = [re.search(rf'<table[^>]* id="{name}" hidden.*?</table>', page, re.S)[0] for name in controls]
    assert [found.count("Heat (1995)") for found in lists] == [10, 3]
    assert "Ann" in lists[0] and str(now.year) in lists[0]


async def test_users_with_the_same_name_are_told_apart_by_their_server(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr("empulse.app.shown_server_names", lambda request: {1: "North", 2: "South"})
    for user, server, plays in (("ann", 1, 2), ("s2-ann", 2, 1)):
        await play(client._test_db, CODEC, plays=plays, at=datetime.now(UTC), user_id=user, server_id=server)

    text = visible_text((await client.get("/api/transcode-causes")).text)
    assert "Emby Web · Ann · North, Ann · South" in text
    assert text.count("Ann · North") == 1 + 2 and text.count("Ann · South") == 1 + 1


async def test_only_rare_causes(client):  # noqa: F811
    await play(client._test_db, CODEC, plays=2, at=datetime.now(UTC), minutes=20)

    text = visible_text((await client.get("/api/transcode-causes?days=7")).text)

    assert text == "40 min of video converted in the last 7 days 2 plays, no cause with 3 or more"


@pytest.mark.parametrize("days, period", [("30", "in the last 30 days"), ("1", "today")])
async def test_nothing_was_converted(client, days, period):  # noqa: F811
    assert visible_text((await client.get(f"/api/transcode-causes?days={days}")).text) == f"No video was converted {period}"
    page = (await client.get("/transcoding")).text
    assert 'id="g-stream-time"' in page and 'id="g-transcode-reasons"' in page


async def test_names_of_devices_and_apps_are_escaped(client):  # noqa: F811
    await play(client._test_db, CODEC, plays=3, at=datetime.now(UTC), client="<b>App", device_name="<img src=x>")

    page = (await client.get("/api/transcode-causes")).text
    assert "<img src=x>" not in page and "<b>App" not in page


async def test_admins_have_the_two_charts_here_and_everyone_else_in_graphs(client):  # noqa: F811
    charts = "g-stream-time", "g-transcode-reasons"
    graphs = (await client.get("/graphs")).text
    assert not [chart for chart in charts if f'id="{chart}"' in graphs]
    assert 'href="/transcoding"' in graphs

    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "ann", "Ann"))
    graphs = (await client.get("/graphs")).text
    assert all(graphs.count(f'id="{chart}"') == 1 for chart in charts)
    assert "/transcoding" not in graphs
    for url in ("/transcoding", "/api/transcode-causes"):
        assert (await client.get(url)).status_code == 403
