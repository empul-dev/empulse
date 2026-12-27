"""What Emby did to a stream: the rule, and that recorded, imported and earlier plays follow it."""

import html
import json
import re

import pytest
import pytest_asyncio

from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.db import history as history_db
from empulse.emby.models import EmbySessionInfo
from empulse.play_scope import EVERYONE
from empulse.stream_kind import stream_kind
from tests.test_web import client  # noqa: F401


def play(method, video=None, audio=None, *, decisions=(None, None), item_type="Movie"):
    """video and audio: whether the details say that it is passed on as it is. None if they do not tell."""
    details = {"transcode": {"is_video_direct": video, "is_audio_direct": audio}} if (video, audio) != (None, None) else {}
    return {
        "play_method": method, "item_type": item_type, "stream_info": json.dumps(details),
        "video_decision": decisions[0], "audio_decision": decisions[1],
    }


@pytest.mark.parametrize("data, kind", [
    (play("Transcode", False, False), "VideoTranscode"),
    (play("Transcode", False, True), "VideoTranscode"),
    (play("Transcode", True, False), "AudioTranscode"),
    (play("Transcode", True, True), "Remux"),
    (play("DirectStream", True, True), "DirectStream"),
    (play("DirectStream"), "DirectStream"),
    (play("DirectStream", True, False), "AudioTranscode"),
    (play("DirectStream", False, True), "VideoTranscode"),
    (play("DirectPlay"), "DirectPlay"),
    (play("DirectPlay", False, False), "DirectPlay"),  # Emby corrects it, or it is one
    (play(None), None),
    # Without details, from what was decided at the start
    (play("Transcode", decisions=("Transcode", "Direct Stream")), "VideoTranscode"),
    (play("Transcode", decisions=("Direct Stream", "Transcode")), "AudioTranscode"),
    (play("Transcode", decisions=("Direct Stream", "Direct Stream")), "Remux"),
    (play("Transcode", decisions=("Direct Play", "Direct Play")), "Transcode"),  # what is recorded if Emby told nothing
    (play("Transcode"), "Transcode"),
    # Until 0.2.26, the decisions stayed those of the first sighting while the details were renewed
    (play("DirectStream", True, False, decisions=("Direct Play", "Direct Play")), "AudioTranscode"),
    (play("Transcode", True, False, decisions=("Direct Stream", "Direct Stream")), "AudioTranscode"),
    (play("Transcode", True, True, decisions=("Direct Stream", "Transcode")), "Remux"),
    # Music has no picture that could be converted
    (play("Transcode", False, False, item_type="Audio"), "AudioTranscode"),
    (play("Transcode", False, True, item_type="Audio"), "Remux"),
    # Damaged details count as none
    ({**play("Transcode"), "stream_info": "{broken"}, "Transcode"),
    ({**play("DirectStream"), "stream_info": None}, "DirectStream"),
    ({**play("DirectStream"), "stream_info": '{"transcode": null}'}, "DirectStream"),
    ({**play("DirectStream"), "stream_info": '{"transcode": "x"}'}, "DirectStream"),
    ({**play("DirectStream"), "stream_info": "[1]"}, "DirectStream"),
])
def test_kind(data, kind):
    assert stream_kind(data) == kind


VIDEO, AUDIO, REMUX = (False, False), (True, False), (True, True)


def sighting(data, method, direct=None, device="dev1"):
    details = {
        "VideoCodec": "h264", "AudioCodec": "aac", "Container": "ts", "IsVideoDirect": direct[0], "IsAudioDirect": direct[1],
    } if direct else None
    return EmbySessionInfo(**{
        **data, "DeviceId": device, "PlayState": {**data["PlayState"], "PlayMethod": method}, "TranscodingInfo": details,
    })


async def recorded(db) -> tuple:
    """Kind and decisions of the only play, which have to fit."""
    [row] = await history_db.get_history(db, EVERYONE)
    assert row["stream_kind"] == stream_kind(row)
    return row["stream_kind"], row["video_decision"], row["audio_decision"]


@pytest.mark.parametrize("sightings, expected", [
    ([("DirectPlay", None), ("DirectPlay", AUDIO), ("Transcode", None)], ("AudioTranscode", "Direct Stream", "Transcode")),
    ([("DirectStream", AUDIO), ("DirectStream", None)], ("AudioTranscode", "Direct Stream", "Transcode")),
    ([("Transcode", VIDEO), ("Transcode", AUDIO)], ("VideoTranscode", "Transcode", "Transcode")),
    ([("Transcode", AUDIO), ("Transcode", VIDEO), ("Transcode", REMUX)], ("VideoTranscode", "Transcode", "Transcode")),
    ([("Transcode", AUDIO), ("Transcode", REMUX), ("DirectPlay", None)], ("AudioTranscode", "Direct Stream", "Transcode")),
    ([("DirectStream", AUDIO), ("Transcode", REMUX)], ("AudioTranscode", "Direct Stream", "Transcode")),
    ([("Transcode", REMUX), ("DirectStream", AUDIO)], ("AudioTranscode", "Direct Stream", "Transcode")),
    ([("Transcode", None), ("Transcode", REMUX)], ("Remux", "Direct Stream", "Direct Stream")),
    ([("DirectStream", None), ("DirectPlay", None)], ("DirectStream", "Direct Play", "Direct Play")),
])
@pytest.mark.parametrize("between", ["nothing", "break", "restart"])
async def test_play_keeps_the_most_expensive_kind(db, sample_emby_session_data, sightings, expected, between):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    for i, seen in enumerate(sightings):
        if i and between == "break":
            await processor.process_sessions([])
        elif i and between == "restart":
            processor = ActivityProcessor(SessionStateTracker(), lambda: db)
        await processor.process_sessions([sighting(sample_emby_session_data, *seen)])
    await processor.process_sessions([])
    assert await recorded(db) == expected


async def test_short_conversion_after_a_break_counts(db, sample_emby_session_data):
    """Progress is written every 30 seconds, a change of the kind at once."""
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    await processor.process_sessions([sighting(sample_emby_session_data, "Transcode", AUDIO)])
    await processor.process_sessions([])
    for direct in (VIDEO, AUDIO):
        await processor.process_sessions([sighting(sample_emby_session_data, "Transcode", direct)])
    assert (await recorded(db))[0] == "VideoTranscode"


async def test_two_devices_on_the_same_play(db, sample_emby_session_data):
    processor = ActivityProcessor(SessionStateTracker(), lambda: db)
    audio = sighting(sample_emby_session_data, "Transcode", AUDIO)
    video = sighting(sample_emby_session_data, "Transcode", VIDEO, device="dev2")
    for sessions in ([audio], [audio, video], [audio], []):
        await processor.process_sessions(sessions)
    assert (await recorded(db))[0] == "VideoTranscode"


async def test_migration_tells_the_kind_of_earlier_plays(db):
    """Also of those an earlier version recorded after the column was added. Others stay as they are."""
    from empulse.database import _migrate
    for i, data in enumerate((play("Transcode", True, False), play("Transcode", decisions=("Direct Stream", "Direct Stream")), play(None))):
        await history_db.insert_history(db, {**data, "session_key": str(i), "started_at": "2026-01-01", "stopped_at": "2026-01-01"})
    await db.executescript(
        "DROP VIEW recorded_plays; DROP VIEW counted_plays; DROP VIEW current_history; DROP INDEX idx_history_plays_by_time;"
        "ALTER TABLE history DROP COLUMN stream_kind;"
    )
    kinds = "SELECT group_concat(COALESCE(stream_kind, '-')) FROM (SELECT * FROM history ORDER BY id)"
    for _ in range(2):
        await _migrate(db)
        assert [row[0] for row in await db.execute_fetchall(kinds)] == ["AudioTranscode,Remux,-"]
    await db.execute("UPDATE history SET stream_kind = NULL WHERE id = 1")
    await db.execute("UPDATE history SET stream_kind = 'VideoTranscode' WHERE id = 2")
    await _migrate(db)
    assert [row[0] for row in await db.execute_fetchall(kinds)] == ["AudioTranscode,VideoTranscode,-"]


KIND_LABELS = {
    "DirectPlay": "Direct Play", "DirectStream": "Direct Stream", "Remux": "Remux",
    "AudioTranscode": "Audio transcode", "VideoTranscode": "Video transcode", "Transcode": "Transcode",
}


@pytest_asyncio.fixture
async def plays(client):  # noqa: F811
    """One play of each kind, named after it."""
    for minute, (kind, data) in enumerate({
        "DirectPlay": play("DirectPlay"), "DirectStream": play("DirectStream"), "Remux": play("Transcode", *REMUX),
        "AudioTranscode": play("DirectStream", *AUDIO), "VideoTranscode": play("Transcode", *VIDEO), "Transcode": play("Transcode"),
    }.items()):
        await history_db.insert_history(client._test_db, {
            **data, "session_key": kind, "user_id": "u", "item_id": kind, "item_name": f"Movie {kind}", "device_name": "TV",
            "started_at": f"2026-01-01T20:0{minute}:00+00:00", "stopped_at": "2026-01-01T22:00:00+00:00", "duration_seconds": 3600,
        })


def titles(page: str) -> list[str]:
    return re.findall(r'class="title-text">Movie (\w+)<', page)


async def test_history_filters_by_kind(client, plays):  # noqa: F811
    page = (await client.get("/history")).text
    [select] = re.findall(r'<select name="stream_kind".*?</select>', page, re.DOTALL)
    offered = re.findall(r'<option value="(\w+)">([^<]+)<', select)
    assert offered == [(kind, label) for kind, label in KIND_LABELS.items() if kind != "Transcode"]
    for kind in KIND_LABELS:
        assert titles((await client.get(f"/api/history-table?stream_kind={kind}")).text) == [kind]
        export = (await client.get(f"/api/export/history?format=json&stream_kind={kind}")).json()
        assert [row["stream_kind"] for row in export] == [kind]


async def test_links_by_play_method_still_work(client, plays):  # noqa: F811
    query = "play_method=Transcode&search=Movie&sort_by=title&sort_order=asc"
    assert titles((await client.get(f"/api/history-table?{query}")).text) == ["Remux", "Transcode", "VideoTranscode"]


async def test_pages_keep_the_kind(client):  # noqa: F811
    for i in range(51):
        await history_db.insert_history(client._test_db, {
            **play("Transcode", *REMUX), "session_key": str(i), "item_name": f"Movie m{i}",
            "started_at": "2026-01-01T20:00:00+00:00", "stopped_at": "2026-01-01T22:00:00+00:00",
        })
    page = (await client.get("/api/history-table?stream_kind=Remux&search=Movie")).text
    [link] = re.findall(r'hx-get="([^"]*page=2[^"]*)"', page)
    assert "Page 1 of 2" in page
    assert len(titles((await client.get(html.unescape(link))).text)) == 1
    assert "stream_kind=Remux" in link


async def test_export_has_the_kind_after_the_earlier_columns(client, plays):  # noqa: F811
    header, *rows = (await client.get("/api/export/history")).text.splitlines()
    assert header == (
        "started_at,stopped_at,user_name,item_name,series_name,item_type,duration_seconds,percent_complete,"
        "play_method,client,device_name,ip_address,stream_kind"
    )
    assert {row.rsplit(",", 1)[1] for row in rows} == set(KIND_LABELS)


async def test_history_says_the_kind_in_words(client, plays):  # noqa: F811
    page = (await client.get("/api/history-table")).text
    assert re.findall(r'data-kind="(\w+)" role="img" aria-label="([^"]+)" title="([^"]+)"', page) == [
        (kind, label, label) for kind, label in reversed(KIND_LABELS.items())
    ]
    for number, kind in enumerate(KIND_LABELS, 1):
        detail = (await client.get(f"/api/history-detail/{number}")).text
        assert re.findall(r'class="play-method-badge" data-kind="(\w+)">([^<]+)<', detail) == [(kind, KIND_LABELS[kind])]


async def test_details_of_a_play_agree_with_its_kind(client):  # noqa: F811
    """Recorded by 0.2.26: the decisions are those of the first sighting."""
    data = play("DirectStream", *AUDIO, decisions=("Direct Play", "Direct Play"))
    info = json.loads(data["stream_info"]) | {"video": {"codec": "H264"}, "audio": {"codec": "DTS"}}
    await history_db.insert_history(client._test_db, {
        **data, "stream_info": json.dumps(info), "session_key": "s", "started_at": "2026-01-01", "stopped_at": "2026-01-01",
    })
    detail = (await client.get("/api/history-detail/1")).text
    assert re.findall(r'class="ds-decision">([^<]+)<', detail) == ["Direct Stream", "Transcode"]
    assert "VideoTranscode" not in detail


async def test_details_of_a_direct_play_do_not_claim_a_conversion(client):  # noqa: F811
    """Emby sends them at the start, before it corrects the method. The cards leave them out too."""
    info = json.loads(play("DirectPlay", *VIDEO)["stream_info"]) | {"video": {"codec": "H264"}, "audio": {"codec": "DTS"}}
    info["transcode"]["reasons"] = ["AudioCodecNotSupported"]
    await history_db.insert_history(client._test_db, {
        "play_method": "DirectPlay", "stream_info": json.dumps(info), "session_key": "s", "started_at": "2026-01-01",
        "stopped_at": "2026-01-01", "video_decision": "Transcode", "audio_decision": "Transcode",
    })
    detail = (await client.get("/api/history-detail/1")).text
    assert re.findall(r'data-kind="(\w+)"', detail) == ["DirectPlay"]
    assert re.findall(r'class="ds-decision">([^<]+)<', detail) == ["Direct Play", "Direct Play"]


@pytest.mark.parametrize("video, sent", [(False, "Unknown"), (True, "10-bit")])
async def test_details_do_not_claim_the_bit_depth_and_range_of_converted_video(client, video, sent):  # noqa: F811
    """Emby does not tell them."""
    info = json.loads(play("Transcode", video, True)["stream_info"]) | {"video": {"codec": "HEVC", "bit_depth": 10, "video_range": "HDR 10"}}
    await history_db.insert_history(client._test_db, {
        "play_method": "Transcode", "stream_info": json.dumps(info), "session_key": "s", "started_at": "2026-01-01", "stopped_at": "2026-01-01",
    })
    detail = (await client.get("/api/history-detail/1")).text
    assert re.findall(r'class="ds-dst">([^<]+)<', detail)[-2:] == [sent, "HDR 10" if video else sent]


@pytest.mark.parametrize("method, direct, label", [
    ("DirectPlay", AUDIO, "Direct Play"), ("DirectStream", REMUX, "Direct Stream"), ("DirectStream", AUDIO, "Audio transcode"),
    ("Transcode", REMUX, "Remux"), ("Transcode", VIDEO, "Video transcode"), ("Transcode", None, "Transcode"), (None, None, "Unknown"),
])
async def test_card_says_the_kind(client, db, sample_emby_session_data, method, direct, label):  # noqa: F811
    state = client._transport.app.state.state_tracker = SessionStateTracker()
    await ActivityProcessor(state, lambda: db).process_sessions([sighting(sample_emby_session_data, method, direct)])
    page = (await client.get("/api/now-playing")).text
    assert re.findall(r'class="play-method"[^>]*>\s*([^<]+?)\s*<', page) == [label]


async def test_migration_raises_a_kind_that_an_earlier_version_left_behind(db):
    """After a downgrade, it goes on with a recorded play and knows nothing of the kind."""
    from empulse.database import _migrate
    for i, (before, after) in enumerate((
        (play("DirectPlay"), play("Transcode", *VIDEO)), (play("Transcode", *VIDEO), play("Transcode", *AUDIO)),
        (play("DirectPlay", *VIDEO), play("DirectPlay", *VIDEO)),
    )):
        await history_db.insert_history(db, {
            **before, "duration_seconds": 3600, "session_key": str(i), "started_at": "2026-01-01", "stopped_at": "2026-01-01"})
        await db.execute("UPDATE history SET play_method = ?, stream_info = ? WHERE session_key = ?",
                         [after["play_method"], after["stream_info"], str(i)])
    await _migrate(db)
    rows = await db.execute_fetchall("SELECT stream_kind FROM history ORDER BY id")
    assert [row[0] for row in rows] == ["VideoTranscode", "VideoTranscode", "DirectPlay"]


@pytest.mark.parametrize("data, seconds, stopped, kind", [
    (play("DirectPlay", *AUDIO), 3600, "2026-12-25", "AudioTranscode"),
    (play("DirectPlay", *REMUX), 3600, "2026-12-25", "Remux"),
    (play("DirectPlay", *AUDIO), 59, "2026-12-25", "DirectPlay"),  # can have ended before Emby corrected it
    (play("DirectPlay", *AUDIO), 3600, "2026-12-27", "DirectPlay"),  # 0.2.27 records the correction
    (play("DirectPlay"), 3600, "2026-12-25", "DirectPlay"),
    (play("DirectPlay", decisions=("Direct Stream", "Transcode")), 3600, "2026-12-25", "DirectPlay"),  # only at the start
])
async def test_migration_corrects_what_was_only_called_direct_play_at_the_start(db, data, seconds, stopped, kind):
    """Until 0.2.26, the play method stayed that of the first sighting."""
    await migrate_from(db, "0.2.27", data, seconds, stopped, kind)


@pytest.mark.parametrize("release, kind", [
    (None, "AudioTranscode"), ("0.2.9", "AudioTranscode"), ("0.2.26", "AudioTranscode"),
    ("0.2.27", "DirectPlay"), ("0.2.27rc4", "DirectPlay"), ("0.3.0", "DirectPlay"), ("unknown", "DirectPlay"),
])
async def test_migration_corrects_all_plays_of_an_earlier_version_whenever_it_was_updated(db, release, kind):
    await migrate_from(db, release, play("DirectPlay", *AUDIO), 3600, "2027-02-01", kind)


async def migrate_from(db, release, data, seconds, stopped, kind):
    """release: the version that last used the database, None if it did not record that yet."""
    from empulse.database import _migrate
    if release:
        await db.execute("CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        await db.execute("INSERT INTO app_metadata VALUES ('release', ?)", [release])
    await history_db.insert_history(db, {
        **data, "duration_seconds": seconds, "session_key": "s", "started_at": "2026-01-01", "stopped_at": f"{stopped}T20:00:00+00:00",
    })
    await db.execute("UPDATE history SET stream_kind = NULL")
    await _migrate(db)
    [row] = await history_db.get_history(db, EVERYONE)
    assert (row["stream_kind"], row["play_method"]) == (kind, "DirectPlay")
