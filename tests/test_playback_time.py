"""Counted time must be backed by observed playback, not by position jumps."""

from datetime import datetime as real_datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from empulse.activity import processor as processor_mod, session_state as state_mod
from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.db import history as history_db
from empulse.emby.models import EmbySessionInfo
from empulse.play_scope import EVERYONE

SEC = 10_000_000
RUNTIME = 7200


class Clock:
    def __init__(self):
        self.now_value = real_datetime.now(timezone.utc)

    def advance(self, seconds):
        self.now_value += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()

    class FakeDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return c.now_value

    monkeypatch.setattr(state_mod, "datetime", FakeDatetime)
    monkeypatch.setattr(processor_mod, "datetime", FakeDatetime)
    return c


@pytest.fixture
def play(db, clock):
    proc = ActivityProcessor(SessionStateTracker(), lambda: db)

    async def poll(position=None, paused=False, item="film-1"):
        """One successful poll; position=None means nothing is playing."""
        sessions = [] if position is None else [EmbySessionInfo(
            Id="s", UserId="u", UserName="Test", DeviceId="d",
            NowPlayingItem={"Id": item, "Name": "Film", "Type": "Movie",
                            "RunTimeTicks": RUNTIME * SEC},
            PlayState={"PositionTicks": int(position * SEC), "IsPaused": paused,
                       "PlayMethod": "DirectPlay"},
        )]
        await proc.process_sessions(sessions, None)

    async def watch(start, seconds, step=10):
        """Regular polls while playing at normal speed, first one at `start`."""
        await poll(start)
        for t in range(step, seconds + 1, step):
            clock.advance(step)
            await poll(start + t)

    async def rows(check=True):
        out = await history_db.get_history(db, EVERYONE)
        for r in out:
            r["elapsed"] = (real_datetime.fromisoformat(r["stopped_at"])
                            - real_datetime.fromisoformat(r["started_at"])).total_seconds()
            if check:
                assert r["duration_seconds"] + r["paused_seconds"] <= r["elapsed"] + 1
        return out

    return SimpleNamespace(poll=poll, watch=watch, rows=rows)


async def test_normal_playback(play, clock):
    await play.watch(0, 1200)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(1210, abs=1)


async def test_resume_reported_as_zero_first(play, clock):
    await play.poll(0)
    clock.advance(10)
    await play.watch(5280, 200)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(220, abs=1)


async def test_seek_to_end_counts_little_time_but_stays_watched(play, clock):
    await play.watch(0, 60)
    clock.advance(10)
    await play.poll(7000)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(80, abs=1)
    assert r["watched"] == 1


async def test_rewound_segment_counts_again(play, clock):
    await play.watch(0, 600)
    clock.advance(10)
    await play.watch(0, 600)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(1220, abs=1)


async def test_pause_is_not_counted(play, clock):
    await play.watch(0, 600)
    clock.advance(10)
    await play.poll(610, paused=True)
    for _ in range(30):
        clock.advance(10)
        await play.poll(610, paused=True)
    clock.advance(10)
    await play.poll(610)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(620, abs=2)
    assert r["paused_seconds"] == pytest.approx(310, abs=2)


async def test_outage_then_session_gone_stops_at_last_sighting(play, clock):
    await play.watch(0, 1500)
    clock.advance(3600)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(1500, abs=1)
    assert r["elapsed"] == pytest.approx(1500, abs=1)


async def test_outage_while_paused_then_session_gone(play, clock):
    await play.watch(0, 900)
    clock.advance(10)
    await play.poll(910, paused=True)
    clock.advance(3600)
    await play.poll()
    [r] = await play.rows()
    assert r["elapsed"] == pytest.approx(910, abs=1)
    assert r["paused_seconds"] <= 1


async def test_outage_but_playback_continued(play, clock):
    await play.watch(0, 600)
    clock.advance(300)
    await play.watch(900, 100)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(1010, abs=1)


async def test_outage_with_partial_progress(play, clock):
    await play.watch(0, 600)
    clock.advance(3600)
    await play.poll(720)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(730, abs=1)


async def test_outage_with_seek_is_limited_by_elapsed_time(play, clock):
    await play.watch(0, 600)
    clock.advance(300)
    await play.poll(6000)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(910, abs=1)


async def test_merge_adds_only_new_time(play, clock):
    await play.watch(0, 900)
    clock.advance(10)
    await play.poll()
    clock.advance(7200)
    await play.watch(900, 600)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows()
    assert r["duration_seconds"] == pytest.approx(910 + 610, abs=2)


async def test_clock_set_back_never_reduces_counted_time(play, clock):
    await play.watch(0, 600)
    clock.advance(-120)
    await play.poll(610)
    out = await play.rows(check=False)
    clock.advance(10)
    await play.poll()
    [r] = await play.rows(check=False)
    assert r["duration_seconds"] >= out[0]["duration_seconds"]
    assert r["duration_seconds"] == pytest.approx(610, abs=1)
