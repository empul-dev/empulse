"""What the cards of the active streams say, from a session of Emby to the page."""

import re
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.emby.models import EmbySessionInfo
from empulse.formatting import DEFAULT_DISPLAY
from tests.test_web import client  # noqa: F401

MINUTE = 600_000_000
UHD = {"Type": "Video", "Codec": "hevc", "Width": 3840, "Height": 1600, "BitRate": 18_000_000}
SURROUND = {"Type": "Audio", "Codec": "eac3", "Channels": 6, "BitRate": 640_000}


@pytest_asyncio.fixture
async def cards(client, db):  # noqa: F811
    """Text of the cards while Emby reports a session with these values."""
    app = client._transport.app
    app.state.state_tracker = SessionStateTracker()
    app.state.display_settings = {**DEFAULT_DISPLAY, "timezone": "UTC", "time_format": "24h"}
    processor = ActivityProcessor(app.state.state_tracker, lambda: db)

    async def show(*, item: dict | None = None, state: dict | None = None, transcoding: dict | None = None) -> str:
        await processor.process_sessions([EmbySessionInfo(**{
            "Id": "s", "UserId": "u", "UserName": "Mia", "Client": "Emby for iOS", "DeviceName": "iPad", "DeviceId": "d",
            "NowPlayingItem": {
                "Id": "42", "Name": "Heat", "Type": "Movie", "RunTimeTicks": 120 * MINUTE, "Container": "mkv",
                "MediaStreams": [UHD, SURROUND], **(item or {}),
            },
            "PlayState": {"PositionTicks": 90 * MINUTE, "PlayMethod": "DirectPlay", **(state or {})},
            "TranscodingInfo": transcoding,
        })])
        page = (await client.get("/api/now-playing")).text
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))

    return show


async def test_direct_play_shows_what_the_file_is(cards):
    text = await cards()
    assert "4K HEVC · 18 Mbps" in text
    assert "→" not in text


async def test_transcode_shows_source_target_and_reason(cards):
    text = await cards(state={"PlayMethod": "Transcode"}, transcoding={
        "VideoCodec": "h264", "AudioCodec": "aac", "Container": "ts", "Bitrate": 8_000_000, "Width": 1920, "Height": 800,
        "AudioChannels": 2, "IsVideoDirect": False, "IsAudioDirect": False,
        "TranscodeReasons": ["ContainerBitrateExceedsLimit", "AudioCodecNotSupported"],
    })
    assert "4K HEVC → 1080p H264 · 18 Mbps → 8 Mbps" in text
    assert "EAC3 5.1 → AAC Stereo" in text
    assert "Bitrate exceeds limit · Audio codec not supported" in text


async def test_only_what_is_transcoded_has_an_arrow(cards):
    text = await cards(state={"PlayMethod": "Transcode"}, transcoding={
        "VideoCodec": "hevc", "AudioCodec": "aac", "Container": "ts", "Bitrate": 18_200_000, "Width": 3840, "Height": 1600,
        "AudioChannels": 6, "IsVideoDirect": True, "IsAudioDirect": False, "TranscodeReasons": ["AudioCodecNotSupported"],
    })
    assert "4K HEVC · 18 Mbps" in text
    assert "EAC3 5.1 → AAC 5.1" in text


async def test_emby_calling_a_starting_transcode_direct_play_is_not_shown_as_a_transcode(cards):
    text = await cards(transcoding={"VideoCodec": "h264", "Bitrate": 8_000_000, "TranscodeReasons": ["DirectPlayError"]})
    assert "4K HEVC · 18 Mbps" in text
    assert "→" not in text and "Direct play error" not in text


async def test_a_transcode_without_reasons_and_details_shows_the_source(cards):
    text = await cards(state={"PlayMethod": "Transcode"})
    assert "4K HEVC · 18 Mbps" in text and "→" not in text


async def test_music_shows_its_audio(cards):
    text = await cards(item={"Type": "Audio", "Container": "flac", "MediaStreams": [
        {"Type": "Audio", "Codec": "flac", "Channels": 2, "BitRate": 912_000}]})
    assert "FLAC Stereo · 912 kbps" in text


async def test_a_file_emby_knows_nothing_about_has_no_line(cards, client):  # noqa: F811
    await cards(item={"MediaStreams": [], "Container": None})
    assert "stream-lines" not in (await client.get("/api/now-playing")).text


async def test_shows_when_the_stream_ends(cards):
    before = datetime.now(timezone.utc)
    text = await cards()
    # 30 of 120 minutes are left; the minute can change during the test
    expected = {(t + timedelta(minutes=30)).strftime("Ends at %H:%M") for t in (before, datetime.now(timezone.utc))}
    assert any(end in text for end in expected)


async def test_a_paused_stream_has_no_end(cards):
    assert "Ends at" not in await cards(state={"IsPaused": True})


async def test_a_stream_of_unknown_length_has_no_end(cards):
    assert "Ends at" not in await cards(item={"RunTimeTicks": None})


async def test_the_sound_is_the_track_that_is_played(cards):
    text = await cards(
        item={"MediaStreams": [
            {**UHD, "Index": 0}, {"Type": "Audio", "Codec": "truehd", "Channels": 8, "BitRate": 4_000_000, "Index": 1},
            {**SURROUND, "Index": 2},
        ]},
        state={"PlayMethod": "Transcode", "AudioStreamIndex": 2},
        transcoding={"AudioCodec": "aac", "AudioChannels": 2, "IsVideoDirect": True, "IsAudioDirect": False},
    )
    assert "EAC3 5.1 → AAC Stereo" in text and "TRUEHD" not in text
    assert "4K HEVC · 18 Mbps" in text


async def test_the_bitrate_of_the_sound_is_not_given_for_the_whole_file(cards):
    text = await cards(item={"MediaStreams": [{**UHD, "BitRate": None}, SURROUND]})
    assert "4K HEVC" in text and "bps" not in text


async def test_the_bitrate_is_that_of_the_picture(cards):
    """For an MKV without tags, Emby gives the bitrate of the whole file as that of the picture."""
    text = await cards(state={"PlayMethod": "Transcode"}, transcoding={
        "VideoCodec": "h264", "Bitrate": 4_000_000, "VideoBitrate": 3_600_000, "Width": 1920, "Height": 800,
        "IsVideoDirect": False, "IsAudioDirect": True})
    assert "18 Mbps → 3.6 Mbps" in text


async def test_what_emby_does_not_call_converted_has_no_arrow(cards):
    text = await cards(state={"PlayMethod": "Transcode"}, transcoding={
        "VideoCodec": "h264", "AudioCodec": "aac", "Bitrate": 8_000_000, "AudioChannels": 2, "IsAudioDirect": False})
    assert "4K HEVC · 18 Mbps" in text and "EAC3 5.1 → AAC Stereo" in text


async def test_no_end_in_the_past_while_emby_is_unreachable(cards, client):  # noqa: F811
    await cards(state={"PositionTicks": 118 * MINUTE})
    [session] = client._transport.app.state.state_tracker.get_all_sessions()
    session["ends_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    assert "Ends at" not in (await client.get("/api/now-playing")).text


@pytest.mark.parametrize("width, height, label", [
    (3632, 1632, "4K"), (1080, 1920, "1080p"), (1920, 800, "1080p"), (1440, 1080, "1080p"), (720, 576, "576p"),
])
async def test_names_the_resolution(cards, width, height, label):
    text = await cards(item={"MediaStreams": [{**UHD, "Width": width, "Height": height}]})
    assert f" {label} HEVC" in text


async def test_a_target_without_height_does_not_get_that_of_the_file(cards):
    text = await cards(state={"PlayMethod": "Transcode"}, transcoding={
        "VideoCodec": "h264", "Width": 1280, "IsVideoDirect": False, "IsAudioDirect": True})
    assert "4K HEVC → 720p H264" in text
