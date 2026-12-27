"""The selected subtitle track and the use of hardware are recorded for later versions."""

import copy
import json
from pathlib import Path

import pytest

from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.db import history as history_db
from empulse.emby.models import EmbySessionInfo
from empulse.formatting import describe_stream, derive_transcode_summary
from empulse.play_scope import EVERYONE

# Emby 4.10.3 burns PGS subtitles into a 10-bit HEVC movie, without hardware. Names, IDs and paths are invented.
SESSION = json.loads((Path(__file__).parent / "data" / "emby_4_10_session.json").read_text())
EXTERNAL = {"Codec": "srt", "Language": "de", "Type": "Subtitle", "Index": 5, "IsExternal": True}
MISSING = object()


def sighting(subtitle=4, *, method="Transcode", details=None, is_reported=True, streams=()):
    """The session with an external subtitle track more, and another selection, play method or TranscodingInfo."""
    session = copy.deepcopy(SESSION)
    session["PlayState"] |= {"SubtitleStreamIndex": subtitle, "PlayMethod": method}
    if subtitle is MISSING:
        del session["PlayState"]["SubtitleStreamIndex"]
    session["NowPlayingItem"]["MediaStreams"] += [EXTERNAL, *streams]
    for field, value in (details or {}).items():
        session["TranscodingInfo"][field] = value
        if value is MISSING:
            del session["TranscodingInfo"][field]
    if not is_reported:
        del session["TranscodingInfo"]
    return session


async def recorded(db, *sightings) -> dict:
    """The details in the history after a play with these sightings."""
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    for session in sightings:
        await processor.process_sessions([EmbySessionInfo(**session)] if session else [])
    await processor.process_sessions([])
    [play] = await history_db.get_history(db, EVERYONE)
    return json.loads(play["stream_info"])


def hardware(info: dict) -> tuple:
    return info["transcode"]["is_decoder_hardware"], info["transcode"]["is_encoder_hardware"]


async def test_session_of_emby(db):
    info = await recorded(db, SESSION)
    assert info["subtitle"] == {"codec": "PGSSUB", "is_external": False}
    assert hardware(info) == (False, False)


async def test_external_subtitles_of_a_direct_play(db):
    info = await recorded(db, sighting(5, method="DirectPlay", is_reported=False))
    assert info["subtitle"] == {"codec": "SRT", "is_external": True}


# Emby leaves the field out if the player did not send one, and 1 is the audio track
@pytest.mark.parametrize("selected", [-1, MISSING, None, 1, 99])
async def test_no_subtitles(db, selected):
    # A track without an index is not the one that is selected by no index
    info = await recorded(db, sighting(selected, streams=[{"Codec": "ass", "Type": "Subtitle"}]))
    assert "subtitle" not in info


async def test_subtitle_fields_emby_does_not_send(db):
    info = await recorded(db, sighting(6, streams=[{"Type": "Subtitle", "Index": 6}]))
    assert info["subtitle"] == {"codec": None, "is_external": None}


# No session with hardware could be recorded, because Emby asks for Premiere
@pytest.mark.parametrize("decoder, encoder", [(True, True), (True, False), (False, True)])
async def test_hardware(db, decoder, encoder):
    info = await recorded(db, sighting(details={"VideoDecoderIsHardware": decoder, "VideoEncoderIsHardware": encoder}))
    assert hardware(info) == (decoder, encoder)


@pytest.mark.parametrize("missing", [
    ("VideoDecoder", "VideoEncoder"),  # if the picture is not converted, and just after the start of a transcode
    ("VideoDecoderIsHardware", "VideoEncoderIsHardware"),
])
async def test_hardware_is_unknown_if_emby_does_not_tell(db, missing):
    info = await recorded(db, sighting(details=dict.fromkeys(missing, MISSING)))
    assert hardware(info) == (None, None)


@pytest.mark.parametrize("pause", [[], [None]])  # also if the play goes on after a break
async def test_details_stay_when_emby_stops_sending_them(db, pause):
    details = {"VideoEncoderIsHardware": True}
    info = await recorded(db, sighting(details=details), *pause, *[sighting(is_reported=False)] * 2)
    assert hardware(info) == (False, True)
    assert info["subtitle"]["codec"] == "PGSSUB"


@pytest.mark.parametrize("selected, subtitle", [(5, {"codec": "SRT", "is_external": True}), (-1, None)])
async def test_other_subtitles_while_emby_sends_no_details(db, selected, subtitle):
    """The selected track is in every sighting, so it is not one of the details that are kept."""
    info = await recorded(db, sighting(2), sighting(selected, is_reported=False))
    assert info.get("subtitle") == subtitle
    assert hardware(info) == (False, False)


async def test_subtitles_stay_when_emby_does_not_tell_the_streams(db):
    without_streams = sighting(is_reported=False)
    without_streams["NowPlayingItem"]["MediaStreams"] = []
    info = await recorded(db, SESSION, without_streams)
    assert info["subtitle"]["codec"] == "PGSSUB"


async def test_only_the_subtitles_are_newer_than_the_details(db):
    """The conversion was of the picture that was played at that time."""
    other_version = sighting(5, is_reported=False)
    other_version["NowPlayingItem"]["MediaStreams"][0] |= {"Codec": "h264", "Height": 1080}
    info = await recorded(db, SESSION, other_version)
    assert (info["video"]["codec"], info["subtitle"]["codec"]) == ("HEVC", "SRT")


async def test_cards_and_history_look_as_before(db):
    info = await recorded(db, SESSION)
    before = {part: values for part, values in info.items() if part != "subtitle"}
    before["transcode"] = {k: v for k, v in info["transcode"].items() if not k.endswith("_hardware")}
    assert len(before["transcode"]) == len(info["transcode"]) - 2
    assert describe_stream(info, "Transcode") == describe_stream(before, "Transcode")
    assert derive_transcode_summary(info) == derive_transcode_summary(before)
