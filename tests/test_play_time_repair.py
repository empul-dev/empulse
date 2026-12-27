"""Check, repair and undo of overcounted play time on a real database file."""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio

from empulse import database
from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker, set_history_id
from empulse.backups import backup_root, validate_backup
from empulse.emby.models import EmbySessionInfo
from empulse.play_time_repair import PlayTimeRepair
from empulse.safe_write import ChangeError
from empulse.web.auth import COOKIE_NAME, create_session_token, hash_token
from tests.test_web import client  # noqa: F401

START = datetime(2026, 5, 1, 20, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def live(tmp_path, monkeypatch):
    """The app's own open connection to a database file."""
    monkeypatch.setattr(database.settings, "db_path", str(tmp_path / "empulse.db"))
    await database.init_db()
    yield database.get_db()
    await database.close_db()


@pytest.fixture
def sessions():
    return SessionStateTracker()


@pytest.fixture
def repair(live, sessions, tmp_path):
    return PlayTimeRepair(tmp_path / "empulse.db", "secret", sessions)


async def add_play(db, *, elapsed, counted, paused=0, started_at=None, stopped_at=None, **extra):
    row = {
        "session_key": "s", "user_id": "u1", "user_name": "Ann", "item_id": "i1",
        "item_name": "Some Movie", "item_type": "Movie",
        "started_at": started_at if started_at is not None else START.isoformat(),
        "stopped_at": stopped_at if stopped_at is not None
        else (START + timedelta(seconds=elapsed)).isoformat(),
        "duration_seconds": counted, "paused_seconds": paused, **extra,
    }
    cursor = await db.execute(
        f"INSERT INTO history ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )
    await db.commit()
    return cursor.lastrowid


async def history(db):
    return [tuple(r) for r in await db.execute_fetchall("SELECT * FROM history ORDER BY id")]


async def counted(db, history_id):
    rows = await db.execute_fetchall(
        "SELECT duration_seconds FROM history WHERE id = ?", [history_id])
    return rows[0][0]


def repair_backups(tmp_path):
    return sorted(backup_root((tmp_path / "empulse.db").resolve()).glob("repair-*"))


class TestCheck:
    async def test_reports_a_play_counted_longer_than_it_lasted(self, live, repair):
        play = await add_play(live, elapsed=210, counted=7500)
        before = await history(live)

        found = await repair.check()

        assert [(p.history_id, p.old_seconds, p.new_seconds) for p in found.plays] == [
            (play, 7500, 210)]
        assert found.removed_seconds == 7290
        assert found.no_longer_counted == 1
        assert await history(live) == before

    @pytest.mark.parametrize(("elapsed", "paused", "count", "new"), [
        (1000, 0, 1060, None),    # exactly one minute more is tolerated
        (1000, 0, 1061, 1000),
        (1000, 300, 760, None),   # pauses do not count as play time
        (1000, 300, 761, 700),
        (55078, 0, 460, None),    # long breaks inside a continued play
        (1000, 0, 0, None),
    ])
    async def test_limit_is_the_time_that_passed_without_pauses(
        self, live, repair, elapsed, paused, count, new
    ):
        await add_play(live, elapsed=elapsed, counted=count, paused=paused)
        found = await repair.check()
        assert [p.new_seconds for p in found.plays] == ([] if new is None else [new])

    async def test_plays_without_usable_times_are_skipped_and_reported(self, live, repair):
        await add_play(live, elapsed=0, counted=500, stopped_at="unknown")
        await add_play(live, elapsed=0, counted=500, started_at="")
        await add_play(live, elapsed=100, counted=500, paused=400)
        await add_play(live, elapsed=-100, counted=500)
        await add_play(live, elapsed=0, counted=20, stopped_at="unknown")
        found = await repair.check()
        assert (found.plays, found.unusable) == ([], 5)

    async def test_malformed_rows_do_not_stop_the_check(self, live, repair):
        """SQLite stores any type, for example in a restored database."""
        await add_play(live, elapsed=100, counted="abc")
        await add_play(live, elapsed=100, counted=500, paused="abc")
        await add_play(live, elapsed=100, counted=500, series_name="Show",
                       season_number="abc", episode_number=1)
        await add_play(live, elapsed=100, counted=500.5)
        await add_play(live, elapsed=100, counted=500, paused=10.5)
        await add_play(live, elapsed=0, counted=500, started_at="0001-01-01T00:00:00+05:00",
                       stopped_at="0001-01-01T00:01:00+05:00")
        found = await repair.check()
        assert ([p.title for p in found.plays], found.unusable) == (["Some Movie"], 5)
        assert (await repair.repair()).play_count == 1

    async def test_times_without_offset_are_utc(self, live, repair):
        await add_play(live, elapsed=0, counted=5000, started_at="2026-05-01T20:00:00",
                       stopped_at="2026-05-01T21:00:00+00:00")
        assert [p.new_seconds for p in (await repair.check()).plays] == [3600]


class TestRepair:
    async def test_lowers_only_the_counted_time_of_affected_plays(self, live, repair):
        wrong = await add_play(live, elapsed=210, counted=7500)
        await add_play(live, elapsed=5000, counted=4900)
        expected = await history(live)
        column = [r[1] for r in await live.execute_fetchall(
            "PRAGMA table_info(history)")].index("duration_seconds")
        expected[0] = expected[0][:column] + (210,) + expected[0][column + 1:]

        result = await repair.repair()

        assert (result.play_count, result.removed_seconds) == (1, 7290)
        assert await history(live) == expected
        assert await counted(live, wrong) == 210
        assert (await repair.check()).plays == []

    async def test_nothing_to_repair_leaves_no_log_and_no_backup(self, live, repair, tmp_path):
        await add_play(live, elapsed=5000, counted=4900)
        assert await repair.repair() is None
        assert await repair.log() == []
        assert repair_backups(tmp_path) == []

    async def test_backs_up_the_values_from_before(self, live, repair, tmp_path):
        play = await add_play(live, elapsed=210, counted=7500)
        await repair.repair()
        [backup] = repair_backups(tmp_path)
        validate_backup(backup)
        copy = sqlite3.connect(backup / "database.sqlite3")
        assert copy.execute("SELECT duration_seconds FROM history WHERE id = ?",
                            [play]).fetchone() == (7500,)
        copy.close()

    async def test_keeps_only_the_latest_repair_backup_and_all_update_backups(
        self, live, repair, tmp_path
    ):
        root = backup_root((tmp_path / "empulse.db").resolve())
        for name in ("update-1", "update-2", "update-3", "update-4"):
            (root / name).mkdir(parents=True)
        for _ in range(2):
            await add_play(live, elapsed=210, counted=7500)
            await repair.repair()
        assert len(repair_backups(tmp_path)) == 1
        assert len(list(root.glob("update-*"))) == 4

    async def test_keeps_its_own_backup_after_the_clock_was_ahead(self, live, repair, tmp_path):
        await add_play(live, elapsed=210, counted=7500)
        await repair.repair()
        [first] = repair_backups(tmp_path)
        first.rename(first.with_name("repair-20991231T000000000000Z-aaaaaaaa"))
        await add_play(live, elapsed=210, counted=7500)
        await repair.repair()
        [kept] = repair_backups(tmp_path)
        assert not kept.name.startswith("repair-2099")

    async def test_no_backup_no_repair(self, live, repair, monkeypatch):
        await add_play(live, elapsed=210, counted=7500)
        before = await history(live)

        def full_disk(*args, **kwargs):
            raise OSError("No space left on device")

        monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
        with pytest.raises(ChangeError):
            await repair.repair()
        assert await history(live) == before
        assert await repair.log() == []

    async def test_failure_half_way_changes_nothing(self, live, repair, tmp_path):
        await add_play(live, elapsed=210, counted=7500)
        await add_play(live, elapsed=210, counted=7500, user_name="fail",
                       started_at="2026-05-01T19:59:59+00:00")  # repaired last
        await live.execute(
            "CREATE TRIGGER fail BEFORE UPDATE ON history WHEN old.user_name = 'fail' "
            "BEGIN SELECT RAISE(ABORT, 'broken'); END")
        await live.commit()
        before = await history(live)
        with pytest.raises(ChangeError):
            await repair.repair()
        assert await history(live) == before
        assert await repair.log() == []
        assert repair_backups(tmp_path) == []

    async def test_keeps_the_last_backup_if_playback_starts_meanwhile(
        self, live, repair, sessions, tmp_path
    ):
        await add_play(live, elapsed=210, counted=7500)
        await repair.repair()
        kept = repair_backups(tmp_path)
        play = await add_play(live, elapsed=210, counted=7500)
        async with sessions.lock:
            task = asyncio.create_task(repair.repair())
            while len(repair_backups(tmp_path)) < 2:
                await asyncio.sleep(0.01)
            sessions.update_session("k", {"progress_ticks": 0})
            set_history_id(sessions.get_session("k"), play)
        assert await task is None
        assert repair_backups(tmp_path) == kept

    async def test_cancelled_request_keeps_the_backup_of_a_finished_repair(
        self, live, repair, tmp_path
    ):
        play = await add_play(live, elapsed=210, counted=7500)
        await live.execute("UPDATE history SET user_name = user_name")  # makes the repair wait
        task = asyncio.create_task(repair.repair())
        while not repair_backups(tmp_path):
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.sleep(0.05)
        await live.commit()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await counted(live, play) == 210
        assert len(repair_backups(tmp_path)) == 1

    async def test_skips_plays_that_are_running(self, live, repair, sessions):
        play = await add_play(live, elapsed=210, counted=7500)
        sessions.update_session("k", {"progress_ticks": 0})
        set_history_id(sessions.get_session("k"), play)
        found = await repair.check()
        assert (found.plays, found.running) == ([], 1)
        assert await repair.repair() is None
        assert await counted(live, play) == 7500

    async def test_waits_while_sessions_are_processed(self, live, repair, sessions):
        """A play continued during the repair would write the old total back."""
        play = await add_play(live, elapsed=210, counted=7500)
        async with sessions.lock:
            task = asyncio.create_task(repair.repair())
            await asyncio.sleep(0.3)
            assert not task.done()
            sessions.update_session("k", {"progress_ticks": 0})
            set_history_id(sessions.get_session("k"), play, base_duration=7500)
        assert await task is None
        assert await counted(live, play) == 7500

    async def test_uncommitted_writes_of_the_app_are_not_mixed_in(self, live, repair):
        play = await add_play(live, elapsed=210, counted=7500)
        await live.execute("UPDATE history SET user_name = 'Bob'")
        task = asyncio.create_task(repair.repair())
        await asyncio.sleep(0.3)
        await live.rollback()
        await task
        rows = await live.execute_fetchall("SELECT user_name, duration_seconds FROM history")
        assert [tuple(r) for r in rows] == [("Ann", 210)]
        assert play

    async def test_only_one_change_at_a_time(self, live, repair, sessions):
        await add_play(live, elapsed=210, counted=7500)
        async with sessions.lock:
            first = asyncio.create_task(repair.repair())
            await asyncio.sleep(0.05)
            with pytest.raises(ChangeError):
                await repair.repair()
            with pytest.raises(ChangeError):
                await repair.undo(1)
        assert (await first).play_count == 1


class TestUndo:
    async def test_restores_the_history_exactly(self, live, repair):
        await add_play(live, elapsed=210, counted=7500)
        await add_play(live, elapsed=1000, counted=1500, paused=100)
        before = await history(live)
        done = await repair.repair()

        undone = await repair.undo(done.id)

        assert (undone.restored, undone.skipped) == (2, 0)
        assert await history(live) == before
        assert len((await repair.check()).plays) == 2

    async def test_keeps_plays_changed_running_or_deleted_since(self, live, repair, sessions):
        changed, running, deleted, same = [
            await add_play(live, elapsed=210, counted=7500) for _ in range(4)]
        done = await repair.repair()
        await live.execute("UPDATE history SET duration_seconds = 260 WHERE id = ?", [changed])
        await live.execute("DELETE FROM history WHERE id = ?", [deleted])
        await live.commit()
        sessions.update_session("k", {"progress_ticks": 0})
        set_history_id(sessions.get_session("k"), running)

        undone = await repair.undo(done.id)

        assert (undone.restored, undone.skipped) == (1, 3)
        assert [await counted(live, i) for i in (changed, running, same)] == [260, 210, 7500]
        # The running one can still be restored once playback ended.
        sessions.clear()
        assert (await repair.log())[0].restorable == 1
        assert (await repair.undo(done.id)).restored == 1
        assert (await repair.log())[0].restorable == 0

    async def test_unknown_repair(self, live, repair):
        assert await repair.undo(99) is None

    async def test_an_undone_repair_cannot_be_undone_through_a_later_one(self, live, repair):
        play = await add_play(live, elapsed=210, counted=7500)
        first = await repair.repair()
        await repair.undo(first.id)
        second = await repair.repair()
        assert (await repair.undo(first.id)).restored == 0
        assert await counted(live, play) == 210
        assert [entry.id for entry in await repair.log()] == [second.id, first.id]


class TestLog:
    async def test_shows_series_under_their_current_name(self, live, repair):
        await add_play(live, elapsed=210, counted=7500, item_type="Episode", series_id="s1",
                       series_name="Old", season_number=1, episode_number=2)
        await live.execute("INSERT INTO series_identity VALUES ('s1', 'Old', 'New')")
        await live.commit()
        assert [p.title for p in (await repair.check()).plays] == ["New (S01 · E02)"]
        done = await repair.repair()
        assert [c.title for c in await repair.changes(done.id)] == ["New (S01 · E02)"]

    async def test_huge_values_do_not_break_the_log(self, live, repair):
        for _ in range(2):
            await add_play(live, elapsed=100, counted=2**63 - 1)
        assert (await repair.repair()).play_count == 2
        assert (await repair.log())[0].restorable == 2

    async def test_shows_old_and_new_values(self, live, repair):
        kept = await add_play(live, elapsed=210, counted=7500)
        gone = await add_play(live, elapsed=100, counted=900)
        done = await repair.repair()
        await live.execute("DELETE FROM history WHERE id = ?", [gone])
        await live.commit()

        [entry] = await repair.log()
        changes = await repair.changes(done.id)

        assert (entry.play_count, entry.removed_seconds, entry.restorable) == (2, 8090, 1)
        assert [(c.history_id, c.old_seconds, c.new_seconds, c.title) for c in changes] == [
            (kept, 7500, 210, "Some Movie"), (gone, 900, 100, None)]


async def test_backup_can_be_restored(live, repair, tmp_path):
    from empulse.restore import restore_backup

    play = await add_play(live, elapsed=210, counted=7500)
    await repair.repair()
    await database.close_db()
    db_path = Path(database.settings.db_path)
    restore_backup(repair_backups(tmp_path)[0], db_path)
    await database.init_db()
    assert await counted(database.get_db(), play) == 7500


@pytest.fixture
def admin(repair, client):  # noqa: F811 - the live database has to be opened first
    client._test_app.state.play_time_repair = repair
    return client


class TestSettings:
    async def test_check_repair_and_undo(self, live, admin):
        await add_play(live, elapsed=210, counted=7500, item_name="<b>Movie</b>", year=2020)
        before = await history(live)

        check = await admin.get("/api/play-time/check")
        assert "&lt;b&gt;Movie&lt;/b&gt; (2020)" in check.text
        assert "2h 5m" in check.text and "3m" in check.text
        assert "2026-05-01 20:00" in check.text
        assert await history(live) == before

        done = await admin.post("/api/play-time/repairs")
        assert "1 play repaired" in done.text
        assert done.headers["HX-Trigger"] == "play-time-changed"
        assert await history(live) != before

        log = await admin.get("/api/play-time/repairs")
        assert "/api/play-time/repairs/1/undo" in log.text
        changes = await admin.get("/api/play-time/repairs/1")
        assert "2h 5m" in changes.text

        undone = await admin.post("/api/play-time/repairs/1/undo")
        assert "1 play restored" in undone.text
        assert await history(live) == before
        log = await admin.get("/api/play-time/repairs")
        assert "/api/play-time/repairs/1/undo" not in log.text

    async def test_times_use_the_display_timezone(self, live, admin):
        admin._test_app.state.display_settings = {
            "date_format": "DD/MM/YYYY", "time_format": "24h",
            "week_start": "monday", "timezone": "Asia/Tokyo"}
        await add_play(live, elapsed=210, counted=7500)
        assert "02/05/2026 05:00" in (await admin.get("/api/play-time/check")).text

    async def test_nothing_found(self, live, admin):
        await add_play(live, elapsed=0, counted=500, stopped_at="unknown")
        check = await admin.get("/api/play-time/check")
        assert "No play needs a repair" in check.text
        assert "1 play skipped" in check.text
        assert 'hx-post="/api/play-time/repairs"' not in check.text
        assert "Nothing was repaired" in (await admin.post("/api/play-time/repairs")).text

    async def test_failure_is_shown(self, live, admin, monkeypatch):
        await add_play(live, elapsed=210, counted=7500)

        def full_disk(*args):
            raise OSError("/secret/path")

        monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
        response = await admin.post("/api/play-time/repairs")
        assert "nothing was changed" in response.text and "/secret/path" not in response.text

    async def test_unknown_repair(self, admin):
        assert (await admin.get("/api/play-time/repairs/9")).status_code == 404
        assert (await admin.post("/api/play-time/repairs/9/undo")).status_code == 404

    async def test_section_is_on_the_settings_page(self, admin):
        assert 'hx-get="/api/play-time/check"' in (await admin.get("/settings")).text

    @pytest.mark.parametrize(("method", "path"), [
        ("GET", "check"), ("GET", "repairs"), ("POST", "repairs"),
        ("GET", "repairs/1"), ("POST", "repairs/1/undo")])
    async def test_admins_only(self, live, admin, method, path):
        play = await add_play(live, elapsed=210, counted=7500)
        token = create_session_token("testsecret", "u1", "viewer")
        now = datetime.now(timezone.utc)
        await admin._test_db.execute(
            "INSERT INTO login_sessions (token_hash, emby_user_id, username, role, created_at, "
            "expires_at) VALUES (?, 'u1', 'Ann', 'viewer', ?, ?)",
            [hash_token(token), now.isoformat(), (now + timedelta(hours=1)).isoformat()])
        await admin._test_db.commit()
        admin.cookies.set(COOKIE_NAME, token)
        assert (await admin.request(method, f"/api/play-time/{path}")).status_code == 403
        assert await counted(live, play) == 7500

    async def test_other_sites_cannot_start_a_repair(self, live, admin):
        play = await add_play(live, elapsed=210, counted=7500)
        response = await admin.post(
            "/api/play-time/repairs", headers={"Origin": "http://evil.example"})
        assert response.status_code == 403
        assert await counted(live, play) == 7500


async def test_a_repaired_play_continues_from_the_repaired_value(live, repair, sessions):
    now = datetime.now(timezone.utc)
    play = await add_play(
        live, elapsed=0, counted=5000, runtime_ticks=7200 * 10**7, progress_ticks=5000 * 10**7,
        started_at=(now - timedelta(seconds=1000)).isoformat(),
        stopped_at=(now - timedelta(seconds=600)).isoformat())
    done = await repair.repair()
    playing = EmbySessionInfo(
        Id="s", UserId="u1", UserName="Ann", DeviceId="d",
        NowPlayingItem={"Id": "i1", "Name": "Some Movie", "Type": "Movie",
                        "RunTimeTicks": 7200 * 10**7},
        PlayState={"PositionTicks": 5000 * 10**7, "IsPaused": False})
    processor = ActivityProcessor(sessions, lambda: live)

    await processor.process_sessions([playing])
    assert (await repair.undo(done.id)).skipped == 1  # running
    [session] = sessions.get_all_sessions()
    session["active_seconds"] = 100.0
    await processor.process_sessions([])

    assert await counted(live, play) == pytest.approx(500, abs=2)
    assert (await repair.undo(done.id)).skipped == 1  # changed since
