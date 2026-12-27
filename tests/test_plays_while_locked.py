"""A play is recorded completely, also if its start or stop finds the database locked."""

import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiosqlite
import httpx
import pytest

from empulse import database
from empulse.activity.poller import SessionPoller
from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.db import history as history_db, users as users_db
from empulse.emby.models import EmbySessionInfo, EmbyUser
from empulse.play_time_repair import PlayTimeRepair
from empulse.removed_users import RemovedUsers
from empulse.safe_write import ChangeError
from tests.test_failed_writes import path  # noqa: F401
from tests.test_playback_time import clock  # noqa: F401
from tests.test_removed_users import add_users

RUNTIME = 6000


def film(percent, *, item="film-1", device="tv"):
    return EmbySessionInfo(
        Id=f"s-{device}", UserId="ann", UserName="Ann", DeviceId=device,
        NowPlayingItem={"Id": item, "Name": item, "Type": "Movie", "RunTimeTicks": RUNTIME * 10**7},
        PlayState={"PositionTicks": percent * RUNTIME * 10**5, "IsPaused": False, "PlayMethod": "DirectPlay"},
    )


@pytest.fixture
async def db(path):  # noqa: F811
    db = database.get_db()
    await db.execute("PRAGMA busy_timeout=0")
    await add_users(db, "ann")
    await db.commit()
    return db


@pytest.fixture
def tracker():
    return SessionStateTracker()


@pytest.fixture
def processor(db, tracker):
    return ActivityProcessor(tracker, lambda: db)


@pytest.fixture
def poll(processor, clock):  # noqa: F811
    async def poll(*sessions, after=10):
        clock.advance(after)
        await processor.process_sessions(list(sessions))

    return poll


@pytest.fixture
def locked(path):  # noqa: F811
    @asynccontextmanager
    async def locked():
        async with aiosqlite.connect(path) as other:
            await other.execute("BEGIN IMMEDIATE")
            yield
            await other.rollback()

    return locked


async def plays(db):
    return [dict(r) for r in await db.execute_fetchall("SELECT * FROM history ORDER BY id")]


async def totals(db):
    [row] = await db.execute_fetchall("SELECT total_plays, total_duration, last_seen FROM users WHERE emby_user_id = 'ann'")
    return tuple(row)


async def test_a_stop_is_written_once_the_lock_is_gone(db, poll, locked, tracker, clock):  # noqa: F811
    await poll(film(50))
    await poll(film(90))
    async with locked():
        await poll()
        stopped = clock.now_value
        assert tracker.get_all_sessions() == []  # not shown as playing
        await poll()
        assert [p["percent_complete"] for p in await plays(db)] == [50]
    await poll()
    await poll()

    [play] = await plays(db)
    assert (play["percent_complete"], play["watched"], play["duration_seconds"]) == (90, 1, 20)
    assert datetime.fromisoformat(play["stopped_at"]) == stopped
    assert await totals(db) == (1, 20, stopped.strftime("%Y-%m-%d %H:%M:%S"))


async def test_a_stop_behind_an_unread_query_is_written_later(db, poll, path):  # noqa: F811
    other_film = film(50, item="film-2", device="phone")
    await poll(film(50), other_film)
    await poll(film(90), other_film)
    async with db.execute("SELECT id FROM history") as unread:
        await unread.fetchone()
        async with aiosqlite.connect(path) as other:
            await other.execute("UPDATE users SET username = 'Anna'")
            await other.commit()
        await poll(other_film)
        assert (await plays(db))[0]["percent_complete"] == 50
    await poll(other_film)
    assert [p["percent_complete"] for p in await plays(db)] == [90, 50]


async def test_totals_that_failed_alone_are_added_once(db, poll, monkeypatch):
    update = users_db.update_user_stats

    async def fail(*args):
        monkeypatch.setattr(users_db, "update_user_stats", update)
        raise sqlite3.OperationalError("database is locked")

    await poll(film(50))
    monkeypatch.setattr(users_db, "update_user_stats", fail)
    await poll()
    assert (await totals(db))[0] == 0
    await poll()
    await poll()
    assert (await totals(db))[:2] == (1, 10)
    assert len(await plays(db)) == 1


async def test_a_start_is_written_once_the_lock_is_gone(db, poll, locked, clock):  # noqa: F811
    async with locked():
        await poll(film(10), film(20, item="film-2", device="phone"))
        started = clock.now_value
        assert await plays(db) == []
    await poll(film(11), film(21, item="film-2", device="phone"))

    found = {p["item_id"]: p for p in await plays(db)}
    assert set(found) == {"film-1", "film-2"}
    assert datetime.fromisoformat(found["film-1"]["started_at"]) == started
    assert found["film-1"]["duration_seconds"] == 10
    await poll()
    assert [p["duration_seconds"] for p in await plays(db)] == [20, 20]


async def test_a_play_that_nobody_could_write_until_it_ended(db, poll, locked):
    async with locked():
        await poll(film(10))
        await poll(film(90))
        await poll()
    await poll()
    [play] = await plays(db)
    assert (play["duration_seconds"], play["watched"]) == (20, 1)
    assert (await totals(db))[:2] == (1, 20)


async def test_a_play_that_goes_on_before_its_stop_was_written_stays_one(db, poll, locked):
    await poll(film(50))
    await poll(film(60))
    async with locked():
        await poll()
        await poll(film(60))
        await poll(film(61))
    await poll(film(62))
    await poll()
    [play] = await plays(db)
    # 20 s until the stop and 30 s after it
    assert (play["percent_complete"], play["duration_seconds"]) == (62, 50)
    assert (await totals(db))[:2] == (2, 50)


async def test_an_error_that_would_repeat_does_not_hold_up_other_plays(db, poll):
    broken = film(10, item="broken")
    broken.now_playing_item.production_year = 2**70  # does not fit into the database
    await poll(broken, film(10, device="phone"))
    assert [p["item_id"] for p in await plays(db)] == ["film-1"]
    await poll()
    await poll(film(10, item="film-2"))
    assert [p["item_id"] for p in await plays(db)] == ["film-1", "film-2"]
    assert (await totals(db))[0] == 1


async def test_changes_by_an_admin_leave_a_stop_alone_that_is_not_written_yet(db, poll, locked, tracker, path):  # noqa: F811
    repair = PlayTimeRepair(path, "secret", tracker)
    await poll(film(50))
    await db.execute("UPDATE history SET duration_seconds = 5000")  # more than has passed since the start
    await db.commit()
    async with locked():
        await poll()
    assert (await repair.check()).running == 1
    assert await repair.repair() is None
    await add_users(db, "ben")
    emby = SimpleNamespace(get_users=AsyncMock(return_value=[EmbyUser(Id="ben", Name="Ben", ServerId="A")]))
    with pytest.raises(ChangeError, match="Still streaming"):
        await RemovedUsers(path, "secret", tracker, emby).delete("ann")
    await poll()
    assert (await plays(db))[0]["duration_seconds"] == 10


async def test_a_stop_is_written_while_emby_cannot_be_reached(db, poll, locked, processor):
    await poll(film(50))
    await poll(film(90))
    async with locked():
        await poll()
    emby = Mock(get_sessions=AsyncMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(httpx.ConnectError):
        await SessionPoller(emby, processor, Mock())._poll()
    assert [p["percent_complete"] for p in await plays(db)] == [90]


async def test_a_start_is_written_while_emby_cannot_be_reached(db, poll, locked, processor, clock):  # noqa: F811
    async with locked():
        await poll(film(50))
        started = clock.now_value
    clock.advance(10)
    emby = Mock(get_sessions=AsyncMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(httpx.ConnectError):
        await SessionPoller(emby, processor, Mock())._poll()
    [play] = await plays(db)
    assert play["percent_complete"] == 50
    assert datetime.fromisoformat(play["started_at"]) == datetime.fromisoformat(play["stopped_at"]) == started


async def test_a_late_stop_does_not_replace_what_another_device_wrote(db, poll, monkeypatch):
    update = history_db.update_active_history

    async def fail(*args):
        monkeypatch.setattr(history_db, "update_active_history", update)
        raise sqlite3.OperationalError("database is locked")

    phone = film(20, device="phone")
    await poll(film(80), phone)
    monkeypatch.setattr(history_db, "update_active_history", fail)
    await poll(film(21, device="phone"), after=40)  # its progress is due, and the lock is gone again
    await poll(film(22, device="phone"))
    assert [p["percent_complete"] for p in await plays(db)] == [22]
