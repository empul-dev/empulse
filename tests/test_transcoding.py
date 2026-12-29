"""The page "Transcoding": what makes a server convert video, one card per transcode cause."""

import asyncio
import html
import json
import re
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from empulse.database import get_db
from empulse.db import history as history_db
from empulse.db.transcoding import get_transcode_causes
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.transcode_causes import describe, steps
from empulse.web import transcoding
from empulse.web.auth import COOKIE_NAME
from tests.test_linked_users import fill
from tests.test_login_per_server import embys  # noqa: F401
from tests.test_server_outages import cinemas, start, synced, until  # noqa: F401
from tests.test_web import _create_viewer_session, client  # noqa: F401

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
PERIOD = Period.last(30, "UTC", now=NOW)
CODEC, BITRATE, SUBTITLES = "VideoCodecNotSupported", "ContainerBitrateExceedsLimit", "SubtitleCodecNotSupported"

_number = count()


async def play(db, *reasons, plays=1, minutes=60, at=NOW, video=None, transcode=None, **fields):
    """Video transcodes, each an hour earlier than the one before."""
    details = {"is_video_direct": False, "is_audio_direct": True, "reasons": list(reasons), **(transcode or {})}
    for hours in range(plays):
        started = at - timedelta(hours=hours + 1)
        await history_db.insert_history(db, {
            "session_key": f"s{next(_number)}", "user_id": "ann", "user_name": "Ann", "client": "Emby Web",
            "device_name": "Laptop", "item_id": "heat", "item_name": "Heat", "item_type": "Movie", "year": 1995,
            "play_method": "Transcode", "started_at": started.isoformat(), "duration_seconds": minutes * 60,
            "stopped_at": (started + timedelta(minutes=minutes)).isoformat(),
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

    assert [tuple(map(describe, cause.facts)) for cause in (await causes(db)).causes] == [facts]


async def test_facts_of_different_plays(db):
    for bitrate, codec in ((10, "HEVC"), (90, "HEVC"), (20, "AV1")):
        await play(db, BITRATE, CODEC, video={"codec": codec, "bitrate": bitrate * 10**6}, transcode=H264)
    # An imported play has no source, and one that lost its details only has the codec it got
    await play(db, BITRATE, CODEC, transcode={"video_codec": "H264", "video_bitrate": 9 * 10**6})

    assert [tuple(map(describe, cause.facts)) for cause in (await causes(db)).causes] == [
        ("files 20\u00a0Mbps, players get 5\u00a0Mbps", "HEVC → H264, AV1 → H264"),
    ]


@pytest.mark.parametrize("stream_info", ["{broken", None, "[1]", '{"video": 1, "transcode": null}'])
async def test_plays_that_lost_their_details(db, stream_info):
    await play(db, plays=3, stream_info=stream_info, video_decision="Transcode", transcode_video_codec="h264")

    assert [(cause.reasons, tuple(map(describe, cause.facts))) for cause in (await causes(db)).causes] == [((), ("to H264",))]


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


CHECK_QUALITY = 'Check the quality setting in the Emby app: "Auto" can pick too little.'
OTHER_SUBTITLES = "Try an external SRT file or another subtitle track."
OTHER_PLAYER = "Try another player or add a second version of the file."


@pytest.mark.parametrize("reasons, expected", [
    ([BITRATE], [CHECK_QUALITY]),
    ([SUBTITLES], [OTHER_SUBTITLES]),
    *(([f"Video{what}NotSupported"], [OTHER_PLAYER])
      for what in ("Codec", "Profile", "Level", "BitDepth", "Range", "RangeType", "Resolution")),
    # Fixing one alone does not stop the transcode
    ([CODEC, SUBTITLES, BITRATE], [CHECK_QUALITY, OTHER_SUBTITLES, OTHER_PLAYER]),
    ([CODEC, "VideoProfileNotSupported"], [OTHER_PLAYER]),
    ([CODEC, "VideoFramerateNotSupported"], [OTHER_PLAYER]),
    # Without a clear cause
    *(([reason], []) for reason in (
        "VideoFramerateNotSupported", "VideoBitrateNotSupported", "RefFramesNotSupported", "InterlacedVideoNotSupported",
        "AnamorphicVideoNotSupported", "SubtitleContentOptionsEnabled", "DirectPlayError", "UnknownVideoStreamInfo",
        "AudioCodecNotSupported", "ContainerNotSupported", "SomethingNew")),
    ([], []),
])
async def test_steps_to_check(db, reasons, expected):
    await play(db, *reasons, plays=3)

    cause, = (await causes(db)).causes
    assert steps(cause, {}) == expected


async def test_only_users_with_plays_from_outside_can_have_met_their_limit(db):
    await play(db, BITRATE, user_id="ann", ip_address="8.8.8.8", server_id=1)
    await play(db, BITRATE, user_id="ben", ip_address="192.168.1.5", server_id=1)
    await play(db, BITRATE, user_id="cat", server_id=1)  # unknown
    await play(db, CODEC, plays=3, user_id="dan", ip_address="8.8.8.8", server_id=1)

    found = {cause.reasons: cause for cause in (await causes(db)).causes}
    limits = {user: f"{user} 4 Mbps" for user in ("ann", "ben", "cat", "dan")}
    assert steps(found[BITRATE,], limits) == [
        CHECK_QUALITY + " Also check the limit in Emby for plays from outside: ann 4 Mbps.",
    ]
    assert steps(found[CODEC,], limits) == [OTHER_PLAYER]
    assert steps(found[BITRATE,], {}) == [CHECK_QUALITY]


def limited(emby, limits):
    """Lets this server tell the limits of its users, in bits per second."""
    user = emby.user
    emby.user = lambda name: (found := user(name)) | {
        "Policy": found["Policy"] | {"RemoteClientBitrateLimit": limits.get(name, 0)}}


async def play_from_outside(*user_ids):
    for user_id in user_ids:
        await play(get_db(), BITRATE, plays=3, at=datetime.now(UTC), user_id=user_id, user_name="Sam",
                   ip_address="8.8.8.8", server_id=2 if user_id.startswith("s2-") else 1)


async def test_the_limit_of_the_user_comes_from_emby(embys, start):  # noqa: F811
    limited(embys["North"], {"sam": 4_000_000})
    async with start("North") as admin:
        await synced("ann", "sam")
        await play_from_outside("ann", "sam")

        text = visible_text((await admin.get("/api/transcode-causes")).text)

        # Ann has none
        assert f"{CHECK_QUALITY} Also check the limit in Emby for plays from outside: Sam 4 Mbps." in text


async def test_limits_of_several_servers_of_which_one_does_not_answer(embys, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(transcoding, "LIMIT_SECONDS", 0)
    limited(embys["North"], {"sam": 4_000_000})
    limited(embys["South"], {"sam": 1_500_000})
    async with start("North", "South") as admin:
        await synced("sam", "s2-sam")
        await play_from_outside("sam", "s2-sam")

        async def step() -> str:
            answer = await admin.get("/api/transcode-causes")
            assert answer.status_code == 200
            return re.search(r"Check the quality.*? 6 h", visible_text(answer.text))[0]

        text = await step()
        assert "Sam · Cinema North 4 Mbps" in text and "Sam · Cinema South 1.5 Mbps" in text

        embys["South"].is_down = True
        text = await step()
        assert "Sam · Cinema North 4 Mbps." in text and "South" not in text

        embys["North"].is_down = True
        assert await step() == f"{CHECK_QUALITY} 6 h"


async def test_a_server_that_hangs_does_not_hold_up_the_page(embys, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(transcoding, "WAIT_SECONDS", 0.05)
    async with start("North") as admin:
        await synced("ann", "sam")
        await play_from_outside("sam")

        async def hang():
            await asyncio.sleep(1)

        monkeypatch.setattr(admin.app.state.emby_client, "get_users", hang)
        async with asyncio.timeout(0.8):
            assert CHECK_QUALITY in visible_text((await admin.get("/api/transcode-causes")).text)


async def test_a_server_known_to_be_down_is_not_asked(embys, start, monkeypatch):  # noqa: F811
    async with start("North") as admin:
        await synced("ann", "sam")
        await play_from_outside("sam")
        embys["North"].is_down = True

        async def is_known():
            return admin.app.state.emby_client.problem == "Emby could not be reached."

        await until(is_known)
        monkeypatch.setattr(transcoding, "_ask_for_limits", None)
        assert CHECK_QUALITY in visible_text((await admin.get("/api/transcode-causes")).text)


async def test_emby_is_only_asked_for_limits_if_they_matter(embys, start, monkeypatch):  # noqa: F811
    async with start("North") as admin:
        await synced("ann", "sam")
        monkeypatch.setattr(transcoding, "_ask_for_limits", None)
        await play(get_db(), CODEC, plays=3, at=datetime.now(UTC), user_id="sam", ip_address="8.8.8.8")
        await play(get_db(), BITRATE, plays=3, at=datetime.now(UTC), user_id="sam", ip_address="192.168.1.5")

        text = visible_text((await admin.get("/api/transcode-causes")).text)
        assert CHECK_QUALITY in text and OTHER_PLAYER in text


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
    assert f"Laptop Emby Web · Ann Bitrate exceeds limit · files 18 Mbps, players get 5 Mbps {CHECK_QUALITY} 18 h 12 plays" in text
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


async def test_everyone_gets_the_causes_in_their_language(client):  # noqa: F811
    """The query remembers them for whoever asks next."""
    video = {"codec": "HEVC", "bitrate": 17_500_000, "framerate": 59.9}
    await play(client._test_db, BITRATE, CODEC, "VideoFramerateNotSupported", plays=3, at=datetime.now(UTC), video=video, transcode=H264)
    await play(client._test_db, SUBTITLES, at=datetime.now(UTC), device_name=None)

    async def ask(language):
        page = await client.get("/api/transcode-causes", headers={"Accept-Language": language})
        return visible_text(page.text)

    first, german, english = await ask("en"), await ask("de"), await ask("en")

    assert first == english
    for text in ("4 h of video converted in the last 30 days", "files 17.5 Mbps, players get 5 Mbps", "59.9 fps → 30 fps",
                 "Bitrate exceeds limit", CHECK_QUALITY, OTHER_PLAYER, "3 plays", "1 more play with other causes"):
        assert text in english, text
    for text in ("In den letzten 30 Tagen wurden 4 h Video umgewandelt", "Dateien 17,5 Mbps, Player erhalten 5 Mbps", "59,9 fps → 30 fps",
                 "Bitrate über dem Limit", "Prüfe die Qualitätseinstellung", "Versuche es mit einem anderen Player", "3 Wiedergaben",
                 "1 weitere Wiedergabe mit anderer Ursache"):
        assert text in german, text
