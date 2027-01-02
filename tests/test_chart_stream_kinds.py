"""The charts of the Graphs page tell what Emby converted, like the history."""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from empulse.db import history as history_db
from empulse.web.auth import COOKIE_NAME
from tests.test_stream_kind import AUDIO, REMUX, VIDEO, play
from tests.test_web import _create_viewer_session, client  # noqa: F401

PLAYS = [
    (play("Transcode", *VIDEO), "Emby Web"),
    (play("Transcode", *AUDIO), "Emby Web"),
    (play("DirectStream", *AUDIO), "Emby Web"),
    (play("Transcode", *REMUX), "Emby Web"),
    (play("Transcode"), "Emby for iOS"),
    (play("DirectStream"), "Emby for iOS"),
    (play("DirectPlay"), "Emby for iOS"),
    (play("Something new"), "Emby for iOS"),
]
KINDS = {
    "VideoTranscode": 1, "AudioTranscode": 2, "Remux": 1, "Transcode": 1, "DirectStream": 1, "DirectPlay": 1, None: 1,
}


async def record(db, data, client_name):
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)
    await history_db.insert_history(db, {
        **data, "session_key": f"{client_name}{started}", "user_id": "u1", "user_name": "Ann", "client": client_name,
        "item_id": "i1", "item_name": "Film", "duration_seconds": 3600,
        "started_at": started.isoformat(), "stopped_at": (started + timedelta(hours=1)).isoformat(),
    })


@pytest.mark.parametrize("chart", [
    "plays-by-stream-type", "transcode-ratio", "top-platforms-stream-type", "top-users-stream-type",
])
async def test_chart_counts_every_play_once_by_its_kind(client, chart):  # noqa: F811
    for data, client_name in PLAYS:
        await record(client._test_db, data, client_name)

    rows = (await client.get(f"/api/charts/{chart}?days=7")).json()

    plays = Counter()
    for row in rows:
        plays[row["stream_kind"]] += row["plays"]
    assert plays == KINDS


async def test_play_method_leaves_out_plays_without_one(client):  # noqa: F811
    await record(client._test_db, play(None), "Emby Web")
    await record(client._test_db, play("DirectPlay"), "Emby for iOS")

    rows = (await client.get("/api/charts/transcode-ratio?days=7")).json()

    assert rows == [{"stream_kind": "DirectPlay", "plays": 1}]


async def test_stream_type_by_date_has_the_devices(client):  # noqa: F811
    for app, device in (("Emby Web", "Chrome"), ("Emby for iOS", "iPhone"), ("Emby for iOS", "iPhone")):
        await record(client._test_db, {**play("Transcode", *AUDIO), "device_name": device}, app)
    await record(client._test_db, {**play("DirectPlay"), "device_name": "TV"}, "Emby for LG")

    rows = (await client.get("/api/charts/plays-by-stream-type?days=7")).json()

    assert [(row["stream_kind"], row["plays"], row["devices"]) for row in rows if row["plays"]] == [
        ("AudioTranscode", 3, [
            {"name": "iPhone", "client": "Emby for iOS", "plays": 2, "user": "Ann"},
            {"name": "Chrome", "client": "Emby Web", "plays": 1, "user": "Ann"},
        ]),
        ("DirectPlay", 1, [{"name": "TV", "client": "Emby for LG", "plays": 1, "user": "Ann"}]),
    ]
    assert all(row["devices"] == [] for row in rows if not row["plays"])


async def test_stream_type_by_date_names_no_user_for_others_than_admins(client):  # noqa: F811
    await record(client._test_db, {**play("DirectPlay"), "device_name": "TV"}, "Emby for LG")

    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "u1", "Ann"))
    rows = (await client.get("/api/charts/plays-by-stream-type?days=7")).json()

    assert [row["devices"] for row in rows if row["plays"]] == [[{"name": "TV", "client": "Emby for LG", "plays": 1}]]
