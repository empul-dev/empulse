import json

import pytest
import pytest_asyncio

from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.emby.models import EmbySessionInfo
from empulse.db import history as history_db
from empulse.play_scope import EVERYONE


class TestActivityProcessor:
    @pytest_asyncio.fixture
    async def processor(self, db):
        tracker = SessionStateTracker()
        proc = ActivityProcessor(tracker, lambda: db)
        return proc, tracker

    def _make_session(self, data: dict) -> EmbySessionInfo:
        return EmbySessionInfo(**data)

    @pytest.mark.asyncio
    async def test_new_session_tracked(self, processor, sample_emby_session_data):
        proc, tracker = processor
        session = self._make_session(sample_emby_session_data)

        await proc.process_sessions([session])
        assert len(tracker.get_all_sessions()) == 1

    @pytest.mark.asyncio
    async def test_stopped_session_writes_history(self, processor, db, sample_emby_session_data):
        proc, tracker = processor
        session = self._make_session(sample_emby_session_data)

        # First poll: session active
        await proc.process_sessions([session])
        assert len(tracker.get_all_sessions()) == 1

        # Second poll: session gone
        await proc.process_sessions([])
        assert len(tracker.get_all_sessions()) == 0

        # History should have one record
        rows = await history_db.get_history(db, EVERYONE)
        assert len(rows) == 1
        assert rows[0]["user_name"] == "TestUser"
        assert rows[0]["item_name"] == "Test Movie"

    @pytest.mark.asyncio
    async def test_live_tv_sessions_ignored(self, processor, db, sample_emby_session_data):
        proc, tracker = processor
        data = dict(sample_emby_session_data)
        data["NowPlayingItem"] = {**data["NowPlayingItem"], "Type": "TvChannel"}
        session = self._make_session(data)

        await proc.process_sessions([session])
        assert len(tracker.get_all_sessions()) == 0

        await proc.process_sessions([])
        assert len(await history_db.get_history(db, EVERYONE)) == 0

    @pytest.mark.asyncio
    async def test_idle_sessions_ignored(self, processor):
        proc, tracker = processor
        idle = self._make_session({
            "Id": "idle1", "UserName": "IdleUser",
            "Client": "Web", "DeviceName": "Chrome",
        })

        await proc.process_sessions([idle])
        assert len(tracker.get_all_sessions()) == 0

    @pytest.mark.asyncio
    async def test_multiple_sessions(self, processor, sample_emby_session_data, sample_emby_episode_data):
        proc, tracker = processor
        s1 = self._make_session(sample_emby_session_data)
        s2 = self._make_session(sample_emby_episode_data)

        await proc.process_sessions([s1, s2])
        assert len(tracker.get_all_sessions()) == 2

    @pytest.mark.asyncio
    async def test_transcode_detection(self, processor, sample_emby_episode_data):
        proc, tracker = processor
        session = self._make_session(sample_emby_episode_data)

        await proc.process_sessions([session])
        sessions = tracker.get_all_sessions()
        assert len(sessions) == 1
        assert sessions[0]["play_method"] == "Transcode"
        assert sessions[0]["transcode_video_codec"] == "h264"

    @pytest.mark.asyncio
    async def test_history_watched_flag(self, processor, db, sample_emby_session_data):
        proc, tracker = processor
        # Set progress to 90% of runtime
        sample_emby_session_data["PlayState"]["PositionTicks"] = 64800000000  # 90% of 72B
        session = self._make_session(sample_emby_session_data)

        await proc.process_sessions([session])
        await proc.process_sessions([])

        rows = await history_db.get_history(db, EVERYONE)
        assert len(rows) == 1
        assert rows[0]["watched"] == 1
        assert rows[0]["percent_complete"] == 90.0

    @pytest.mark.asyncio
    async def test_transcode_reasons_captured_in_stream_info(self, processor, db, sample_emby_episode_data):
        import json

        proc, tracker = processor
        session = self._make_session(sample_emby_episode_data)

        await proc.process_sessions([session])
        await proc.process_sessions([])  # stop -> flush to history

        rows = await history_db.get_history(db, EVERYONE)
        assert len(rows) == 1
        info = json.loads(rows[0]["stream_info"])
        assert info["transcode"]["reasons"] == ["ContainerNotSupported"]


def _sighting(data, method, is_transcoding, codec="h264"):
    details = {"VideoCodec": codec, "AudioCodec": "aac", "Container": "ts", "IsVideoDirect": False, "IsAudioDirect": False}
    return EmbySessionInfo(**{
        **data, "PlayState": {**data["PlayState"], "PlayMethod": method},
        "TranscodingInfo": details if is_transcoding else None,
    })


@pytest.mark.parametrize("sightings, method, codec", [
    # Emby 4.10 at the start of a transcode, until the player first reports its progress
    ([("DirectPlay", False), ("DirectPlay", True), ("DirectPlay", False), ("Transcode", False)], "Transcode", "h264"),
    ([("DirectPlay", False), ("Transcode", True)], "Transcode", "h264"),
    ([("Transcode", True), ("Transcode", False)], "Transcode", "h264"),
    ([("Transcode", True), (None, False)], "Transcode", "h264"),
    ([("Transcode", True), ("DirectPlay", False)], "Transcode", "h264"),  # transcoded for a part of it
    ([("DirectPlay", False), ("DirectPlay", False)], "DirectPlay", None),
])
async def test_history_has_the_play_method_emby_settled_on(db, sample_emby_session_data, sightings, method, codec):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    for sighting in sightings:
        await processor.process_sessions([_sighting(sample_emby_session_data, *sighting)])
    await processor.process_sessions([])
    [play] = await history_db.get_history(db, EVERYONE)
    assert (play["play_method"], play["transcode_video_codec"]) == (method, codec)
    assert play["video_decision"] == ("Transcode" if codec else "Direct Play")
    assert ("transcode" in json.loads(play["stream_info"])) == bool(codec)


async def test_play_method_is_corrected_while_it_plays(db, sample_emby_session_data):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    await processor.process_sessions([_sighting(sample_emby_session_data, "DirectPlay", False)])
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", True)])
    [play] = await history_db.get_history(db, EVERYONE)
    assert play["play_method"] == "Transcode"


@pytest.mark.parametrize("sighting", [("DirectPlay", False), ("Transcode", False)])
@pytest.mark.parametrize("is_restarted", [False, True])
async def test_resumed_transcode_stays_one(db, sample_emby_session_data, sighting, is_restarted):
    """The first sightings after a break, or after a restart of Empulse, say less than what is recorded."""
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", True)])
    if is_restarted:
        processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    else:
        await processor.process_sessions([])
    for _ in range(2):
        await processor.process_sessions([_sighting(sample_emby_session_data, *sighting)])
    await processor.process_sessions([])
    [play] = await history_db.get_history(db, EVERYONE)
    assert (play["play_method"], play["transcode_video_codec"], play["video_decision"]) == ("Transcode", "h264", "Transcode")
    assert "transcode" in json.loads(play["stream_info"])


async def test_live_view_shows_how_it_plays_now(db, sample_emby_session_data):
    tracker = SessionStateTracker()
    processor = ActivityProcessor(tracker, lambda: db)
    for sighting in (("Transcode", True), ("DirectPlay", False)):
        await processor.process_sessions([_sighting(sample_emby_session_data, *sighting)])
    assert tracker.get_all_sessions()[0]["play_method"] == "DirectPlay"


async def test_transcode_on_one_of_two_devices_stays_one(db, sample_emby_session_data):
    """Both write to the same play."""
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    direct = _sighting(sample_emby_session_data, "DirectPlay", False)
    transcoding = _sighting({**sample_emby_session_data, "DeviceId": "dev2"}, "Transcode", True)
    for sessions in ([direct], [direct, transcoding], [direct, transcoding], [direct], []):
        await processor.process_sessions(sessions)
    [play] = await history_db.get_history(db, EVERYONE)
    assert (play["play_method"], play["transcode_video_codec"], play["video_decision"]) == ("Transcode", "h264", "Transcode")


async def test_resumed_transcode_takes_the_newer_details(db, sample_emby_session_data):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", True)])
    await processor.process_sessions([])
    await processor.process_sessions([_sighting(sample_emby_session_data, "DirectPlay", True, "hevc")])
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", False)])
    [play] = await history_db.get_history(db, EVERYONE)
    assert (play["play_method"], play["transcode_video_codec"]) == ("Transcode", "hevc")


async def test_changing_frame_rate_is_not_written_with_every_poll(db, sample_emby_session_data):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", True)])
    before = db.total_changes
    for rate in range(20, 30):
        session = _sighting(sample_emby_session_data, "Transcode", True)
        session.transcoding_info.framerate = rate
        await processor.process_sessions([session])
    assert db.total_changes == before


async def test_direct_stream_keeps_details_emby_sends_only_at_first(db, sample_emby_session_data):
    """Emby 4.10 sends them for a few seconds and then never again."""
    tracker = SessionStateTracker()
    processor = ActivityProcessor(tracker, lambda: db)
    for is_transcoding in (True, False, False):
        await processor.process_sessions([_sighting(sample_emby_session_data, "DirectStream", is_transcoding)])
    assert '"transcode"' in tracker.get_all_sessions()[0]["stream_info"]
    await processor.process_sessions([])
    await processor.process_sessions([_sighting(sample_emby_session_data, "DirectStream", False)])  # goes on after a break
    assert '"transcode"' in tracker.get_all_sessions()[0]["stream_info"]
    await processor.process_sessions([])
    [play] = await history_db.get_history(db, EVERYONE)
    assert (play["play_method"], play["transcode_audio_codec"], play["audio_decision"]) == ("DirectStream", "aac", "Transcode")


async def test_details_of_another_audio_track_are_not_kept(db, sample_emby_session_data):
    tracker = SessionStateTracker()
    processor = ActivityProcessor(tracker, lambda: db)
    data = {**sample_emby_session_data, "NowPlayingItem": {**sample_emby_session_data["NowPlayingItem"], "MediaStreams": [
        {"Type": "Audio", "Codec": "dts", "Index": 1}, {"Type": "Audio", "Codec": "aac", "Index": 2}]}}
    for track, is_transcoding in ((1, True), (2, False)):
        data["PlayState"] = {**data["PlayState"], "AudioStreamIndex": track}
        await processor.process_sessions([_sighting(data, "DirectStream", is_transcoding)])
    info = json.loads(tracker.get_all_sessions()[0]["stream_info"])
    assert info["audio"]["codec"] == "AAC" and "transcode" not in info


async def test_details_of_a_transcode_are_not_those_of_a_direct_stream(db, sample_emby_session_data):
    tracker = SessionStateTracker()
    processor = ActivityProcessor(tracker, lambda: db)
    await processor.process_sessions([_sighting(sample_emby_session_data, "Transcode", True)])
    await processor.process_sessions([_sighting(sample_emby_session_data, "DirectStream", False)])
    assert '"transcode"' not in tracker.get_all_sessions()[0]["stream_info"]
    await processor.process_sessions([])
    await processor.process_sessions([_sighting(sample_emby_session_data, "DirectStream", False)])
    assert '"transcode"' not in tracker.get_all_sessions()[0]["stream_info"]
