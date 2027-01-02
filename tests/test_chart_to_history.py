"""A click on a part of a chart opens the plays it counts in the history."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from empulse.db import history as history_db
from empulse.web.auth import COOKIE_NAME
from tests.test_chart_transcode_reasons import play as record
from tests.test_stream_kind import AUDIO, play
from tests.test_web import _create_viewer_session, client  # noqa: F401

NOW = datetime.now(timezone.utc).replace(microsecond=0)
YESTERDAY = (NOW - timedelta(days=1)).isoformat()


@pytest.fixture
async def plays(client):  # noqa: F811
    db = client._test_db
    audio, both = ["AudioCodecNotSupported"], ["AudioCodecNotSupported", "ContainerNotSupported"]
    rare = [[f"Rare{n}Reason"] for n in range(7)]
    for app in ("Emby Web", "Fire TV & Co"):
        for reasons in (audio, both, [], ["VideoRangeNotSupported"], ["VideoRangeTypeNotSupported"], *rare, *rare[:5]):
            await record(db, app, reasons, started_at=YESTERDAY)
    await record(db, "Emby Web", stream_info={}, started_at=YESTERDAY)
    await record(db, "Emby Web", audio, started_at=YESTERDAY, duration_seconds=60)
    await record(db, "Emby Web", audio, started_at=(NOW - timedelta(days=9)).isoformat())
    await record(db, "Emby Web", audio, started_at=YESTERDAY, play_method="DirectPlay")
    for data in (play(None), play("Transcode"), play("Transcode", *AUDIO)):
        await history_db.insert_history(db, {
            **data, "session_key": str(id(data)), "user_id": "u2", "user_name": "Bob", "item_id": "i2", "item_name": "Film",
            "started_at": NOW.isoformat(), "stopped_at": NOW.isoformat(), "duration_seconds": 3600})
    return client


async def exported(browser, **filters):  # noqa: F811
    answer = await browser.get("/api/export/history", params={"format": "json", "counted": 1, **filters})
    assert answer.status_code == 200
    return answer.json()


async def test_each_part_of_the_reasons_leads_to_as_many_plays(plays):
    chart = (await plays.get("/api/charts/transcode-reasons?days=7")).json()

    assert {"Other", "Unknown"} < set(chart["reasons"])
    for reason in chart["reasons"]:
        for client_name, count in zip(chart["clients"], chart["counts"][reason]):
            found = await exported(
                plays, client=client_name, reason=chart["codes"][reason], **{"from": chart["from"], "to": chart["to"]})
            assert len(found) == count, (reason, client_name)


@pytest.mark.parametrize("app, reasons, label", [
    ("", ["AudioCodecNotSupported"], "Audio codec not supported"),
    ("TV", ["VideoRangeNotSupported", "VideoRangeTypeNotSupported"], "Video range (HDR/SDR) not supported"),  # the same label
    ("TV", ["ContainerNotSupported", "ContainerNotSupported"], "Container not supported"),
    ("TV", [""], "Unknown"),
])
async def test_a_play_counts_once_in_the_chart_and_in_the_history(client, app, reasons, label):  # noqa: F811
    await record(client._test_db, app, reasons, started_at=YESTERDAY)
    await record(client._test_db, "Another app", reasons, started_at=YESTERDAY)

    chart = (await client.get("/api/charts/transcode-reasons?days=7")).json()
    found = await exported(client, client=app, reason=chart["codes"][label])

    assert chart["counts"][label][chart["clients"].index(app)] == 1
    assert [play["client"] for play in found] == [app]


async def test_a_play_with_several_rare_reasons_counts_once_as_other(client):  # noqa: F811
    for reasons in (*[[f"Common{n}Reason"] for n in range(6)] * 2, ["RareReason", "RarerReason"]):
        await record(client._test_db, "TV", reasons, started_at=YESTERDAY)

    chart = (await client.get("/api/charts/transcode-reasons?days=7")).json()

    assert chart["counts"]["Other"] == [1]
    assert [device["plays"] for device in chart["devices"]["Other"][0]] == [1]
    assert len(await exported(client, client="TV", reason=chart["codes"]["Other"])) == 1


async def test_other_leads_to_all_its_plays_however_many_reasons_it_has(client):  # noqa: F811
    for reason in (*[f"Common{n}Reason" for n in range(6)] * 2, *[f"Rare{n}Reason" for n in range(60)]):
        await record(client._test_db, "TV", [reason], started_at=YESTERDAY)

    chart = (await client.get("/api/charts/transcode-reasons?days=7")).json()
    found = await exported(client, client="TV", reason=chart["codes"]["Other"])

    assert len(found) == chart["counts"]["Other"][0] > 50


async def test_an_app_without_a_name_can_be_removed_from_the_history(client):  # noqa: F811
    page = (await client.get("/history?client=&counted=1")).text
    assert page.count('class="filter-chip"') == 2 and "Unknown app" in page


async def test_each_part_of_the_stream_types_leads_to_as_many_plays(plays):
    rows = (await plays.get("/api/charts/plays-by-stream-type?days=3")).json()

    assert None in {row["stream_kind"] for row in rows}
    for row in rows:
        found = await exported(plays, stream_kind=row["stream_kind"] or "Unknown", **{"from": row["date"], "to": row["date"]})
        assert len(found) == row["plays"], row


async def test_other_pages_keep_the_part(plays):
    for _ in range(60):
        await record(plays._test_db, "Fire TV & Co", ["AudioCodecNotSupported"], started_at=YESTERDAY)
    params = {"client": "Fire TV & Co", "reason": ["AudioCodecNotSupported", "Other"], "counted": 1}

    first = (await plays.get("/api/history-table", params=params)).text
    [following] = re.findall(r'hx-get="([^"]+page=2[^"]*)"', first)
    second = (await plays.get(following.replace("&amp;", "&"))).text

    assert first.count('class="history-row"') == 50 and second.count('class="history-row"') == 12


async def test_the_history_shows_what_was_chosen(plays):
    page = (await plays.get("/history", params={
        "from": "2026-12-01", "to": "2026-12-01", "client": "<b>TV</b>", "stream_kind": "Transcode",
        "reason": ["VideoRangeNotSupported", "VideoRangeTypeNotSupported"], "counted": 1})).text

    assert page.count('class="filter-chip"') == 4
    assert "&lt;b&gt;TV&lt;/b&gt;" in page and "<b>TV" not in page
    assert page.count("Video range (HDR/SDR) not supported") == 1
    assert '<option value="Transcode" selected>' in page
    assert 'class="filter-chip"' not in (await plays.get("/history")).text


@pytest.mark.parametrize("days", [("x", "y"), ("", ""), ("0001-01-01", "9999-12-31"), ("2026-13-01", "2026-13-02"), ("2026-12-02", "2026-12-01")])
async def test_impossible_days_are_ignored(plays, days):
    params = dict(zip(("from", "to"), days))
    assert (await plays.get("/history", params=params)).status_code == 200
    assert len(await exported(plays, **params)) == len(await exported(plays))


async def test_the_part_does_not_open_plays_of_others(plays):
    plays.cookies.set(COOKIE_NAME, await _create_viewer_session(plays._test_db, "u2", "Bob"))
    assert await exported(plays, client="Emby Web") == []
    assert len(await exported(plays)) == 3
