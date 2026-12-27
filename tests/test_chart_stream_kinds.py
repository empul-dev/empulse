"""The charts of the Graphs page tell what Emby converted, like the history."""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from empulse.db import history as history_db
from tests.test_stream_kind import AUDIO, REMUX, VIDEO, play
from tests.test_web import client  # noqa: F401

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
