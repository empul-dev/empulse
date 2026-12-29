"""Import of plays from the Emby plugin Playback Reporting, on a real database file."""

import html
import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest

from empulse import database
from empulse.activity.processor import ActivityProcessor
from empulse.backups import backup_root, validate_backup
from empulse.db import history as history_db, review as review_db, stats as stats_db, users as users_db
from empulse.emby.client import EmbyClient
from empulse.emby.models import EmbySessionInfo, PlaybackReportingRow
from empulse.emby.server import EmbyServer
from empulse.i18n import message_of, set_language, t
from empulse.period import Period
from empulse.play_scope import EVERYONE
from empulse.playback_import import ImportablePlay, ImportCheck, ImportEntry, PlaybackImport, _Part
from empulse.removed_users import RemovedUsers
from empulse.safe_write import ChangeError
from empulse.web.auth import COOKIE_NAME
from tests.test_play_time_repair import add_play, live, sessions  # noqa: F401
from tests.test_removed_users import add_login, add_users
from tests.test_web import client  # noqa: F401

SERVER = ZoneInfo("Europe/Berlin")
START = datetime(2026, 5, 1, 20, 0, tzinfo=timezone.utc)
MINUTE = 60
COLUMNS = (
    "DateCreated", "UserId", "ItemId", "ItemType", "ItemName", "PlaybackMethod", "ClientName", "DeviceName",
    "PlayDuration", "PauseDuration", "RemoteAddress", "TranscodeReasons",
)


class FakeEmby:
    """Emby with the plugin. It runs the queries for real, on the table the plugin creates."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute(
            "CREATE TABLE PlaybackActivity (DateCreated DATETIME NOT NULL, UserId TEXT, ItemId TEXT, ItemType TEXT, "
            "ItemName TEXT, PlaybackMethod TEXT, ClientName TEXT, DeviceName TEXT, PlayDuration INT, "
            "PauseDuration INT, RemoteAddress TEXT, TranscodeReasons TEXT)")
        self.users = {"ann": "Ann", "ben": "Ben"}
        self.items = {}
        self.sessions = []
        self.queries = []
        self.answer = None  # instead of running the query
        self.movie("1", "Some Movie", runtime=100 * MINUTE)

    def movie(self, item_id, name, runtime=None, **fields):
        self.items[item_id] = {
            "Id": item_id, "Name": name, "Type": "Movie", "ProductionYear": 2020,
            "RunTimeTicks": runtime and runtime * 10_000_000, **fields}

    def episode(self, item_id, series, season, number, title, runtime=45 * MINUTE):
        self.movie(item_id, title, runtime, Type="Episode", SeriesName=series, SeriesId="900",
                   ParentIndexNumber=season, IndexNumber=number)

    def row(self, start=START, minutes=60, paused=0, **values):
        local = start.astimezone(SERVER).strftime("%Y-%m-%d %H:%M:%S.%f") + "0" if isinstance(start, datetime) else start
        row = dict(zip(COLUMNS, (
            local, "ann", "1", "Movie", "Some Movie", "DirectPlay", "Emby Web", "Firefox",
            minutes * MINUTE, paused * MINUTE, "192.168.1.5", ""), strict=True)) | values
        self.db.execute(f"INSERT INTO PlaybackActivity VALUES ({', '.join('?' * len(COLUMNS))})", list(row.values()))

    def handle(self, request):
        path = request.url.path
        if path == "/Users":
            return httpx.Response(200, json=[{"Id": i, "Name": n, "ServerId": "A"} for i, n in self.users.items()])
        if path == "/Sessions":
            return httpx.Response(200, json=self.sessions)
        if path == "/Items":
            ids = request.url.params["Ids"].split(",")
            return httpx.Response(200, json={"Items": [self.items[i] for i in ids if i in self.items]})
        assert (request.method, path) == ("POST", "/user_usage_stats/submit_custom_query")
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer:
            return self.answer
        body = json.loads(request.content)
        assert body["ReplaceUserId"] is False
        self.queries.append(body["CustomQueryString"])
        cursor = self.db.execute(body["CustomQueryString"])
        rows = [[None if v is None else str(v) for v in row] for row in cursor]
        return httpx.Response(200, json={"colums": [c[0] for c in cursor.description], "results": rows, "message": ""})


@pytest.fixture
def server_timezone(monkeypatch):
    """SQLite converts local times with the timezone of the process."""
    monkeypatch.setenv("TZ", str(SERVER))
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def emby(server_timezone):
    fake = FakeEmby()
    yield fake
    fake.db.close()


@pytest.fixture
async def importer(live, sessions, tmp_path, emby):  # noqa: F811
    emby_client = EmbyClient(EmbyServer("http://localhost:8096"))
    await emby_client.close()
    emby_client._client = httpx.AsyncClient(transport=httpx.MockTransport(emby.handle))
    yield PlaybackImport(tmp_path / "empulse.db", "secret", sessions, emby_client)
    await emby_client.close()


async def plays(db):
    return [dict(r) for r in await db.execute_fetchall("SELECT * FROM history ORDER BY started_at, id")]


async def imported(db, importer):
    await importer.run()
    return await plays(db)


def backups(tmp_path):
    return sorted(backup_root((tmp_path / "empulse.db").resolve()).glob("import-*"))


def in_german(error):
    set_language("de")
    try:
        return t(message_of(error))
    finally:
        set_language("en")


class TestRead:
    async def test_play_is_taken_over(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=60, paused=10)
        [play] = await imported(live, importer)
        assert {k: play[k] for k in (
            "user_id", "user_name", "client", "device_name", "ip_address", "item_id", "item_name", "item_type", "year",
            "runtime_ticks", "progress_ticks", "play_method", "started_at", "stopped_at", "duration_seconds",
            "paused_seconds", "percent_complete", "watched",
        )} == {
            "user_id": "ann", "user_name": "Ann", "client": "Emby Web", "device_name": "Firefox",
            "ip_address": "192.168.1.5", "item_id": "1", "item_name": "Some Movie", "item_type": "Movie", "year": 2020,
            "runtime_ticks": 60_000_000_000, "progress_ticks": 30_000_000_000, "play_method": "DirectPlay",
            "started_at": "2026-05-01T20:00:00+00:00", "stopped_at": "2026-05-01T21:00:00+00:00",
            "duration_seconds": 3000, "paused_seconds": 600, "percent_complete": 50.0, "watched": 0,
        }

    async def test_summer_and_winter_time_of_the_server(self, live, importer, emby):  # noqa: F811
        emby.row("2026-01-15 20:00:00.1234567", UserId="ann")
        emby.row("2026-04-15 20:00:00.1234567", UserId="ben")
        assert [p["started_at"] for p in await imported(live, importer)] == [
            "2026-01-15T19:00:00+00:00", "2026-04-15T18:00:00+00:00"]

    async def test_only_reads_page_by_page(self, live, importer, emby, monkeypatch):  # noqa: F811
        monkeypatch.setattr("empulse.emby.client.PLAYBACK_REPORTING_PAGE", 2)
        for day in range(5):
            emby.row(START - timedelta(days=3 * day))
        assert len(await imported(live, importer)) == 5
        assert len(emby.queries) == 3
        assert all(q.startswith("SELECT ") and ";" not in q for q in emby.queries)

    async def test_a_server_that_repeats_a_page_is_not_asked_forever(self, live, importer, emby, monkeypatch):  # noqa: F811
        monkeypatch.setattr("empulse.emby.client.PLAYBACK_REPORTING_PAGE", 1)
        emby.row()
        real_handle, asked = emby.handle, []

        def first_page(request):
            if request.url.path.startswith("/user_usage_stats"):
                asked.append(request)
                assert len(asked) < 5
                request = asked[0]
            return real_handle(request)
        importer._client._client = httpx.AsyncClient(transport=httpx.MockTransport(first_page))
        with pytest.raises(ChangeError, match="^Emby sent an incomplete answer.$"):
            await importer.run()
        assert await plays(live) == []

    @pytest.mark.parametrize("answer, text", [
        (httpx.Response(404), "Playback Reporting is not installed in Emby."),
        (httpx.Response(200, json={"colums": [], "results": [], "message":
            "Error Running Query</br>Exception of type 'SQLitePCL.pretty.SQLiteException' was thrown."
            "<pre>Error: no such table: PlaybackActivity\n   at SQLitePCL.pretty</pre>"}),
         "Playback Reporting answered with an error: no such table: PlaybackActivity"),
        (httpx.ConnectError("down"), "Emby could not be reached."),
        (httpx.ReadTimeout("slow"), "Emby could not be reached."),
        (httpx.Response(500), "Emby could not be reached."),
        (httpx.Response(401), "Emby did not accept the API key."),
        (httpx.Response(200, text="<html>"), "Emby sent an unexpected answer."),
        (httpx.Response(200, json=["?"]), "Emby sent an unexpected answer."),
    ])
    async def test_failure_changes_nothing(self, live, importer, emby, tmp_path, answer, text):  # noqa: F811
        emby.answer = answer
        for action in (importer.check, importer.run):
            with pytest.raises(ChangeError, match=f"^{re.escape(text)}$"):
                await action()
        assert await plays(live) == [] and backups(tmp_path) == []

    @pytest.mark.parametrize("answer, text", [
        (httpx.Response(404), "Playback Reporting ist in Emby nicht installiert."),
        (httpx.Response(200, json={"colums": [], "results": [], "message": "<pre>Error: no such table: 100% %(x)s</pre>"}),
         "Playback Reporting hat einen Fehler gemeldet: no such table: 100% %(x)s"),
        (httpx.Response(401), "Emby hat den API-Schlüssel nicht akzeptiert."),
        (httpx.ConnectError("down"), "Emby war nicht erreichbar."),
        (httpx.Response(200, text="<html>"), "Emby hat unerwartet geantwortet."),
    ])
    async def test_failure_in_german(self, importer, emby, answer, text):
        emby.answer = answer
        with pytest.raises(ChangeError) as failure:
            await importer.check()
        assert in_german(failure.value) == text

    async def test_empty_plugin(self, importer, emby):
        assert (await importer.check()).plays == []
        # What the plugin says when a query has neither rows nor columns
        emby.answer = httpx.Response(200, json={"colums": [], "results": [], "message":
            "Query executed, no data returned.</br>Number of rows effected : 0"})
        assert (await importer.check()).plays == []
        assert await importer.run() is None

    async def test_columns_that_old_rows_lack(self, live, importer, emby):  # noqa: F811
        emby.row(PauseDuration=None, RemoteAddress=None, TranscodeReasons=None, PlaybackMethod=None)
        [play] = await imported(live, importer)
        assert (play["duration_seconds"], play["paused_seconds"], play["ip_address"], play["play_method"]) == (
            3600, 0, None, None)

    @pytest.mark.parametrize("broken", [
        {"start": "yesterday"}, {"start": ""}, {"start": "0001-01-01 00:00:00"}, {"start": "2000-01-01 00:10:00"}, {"UserId": None}, {"ItemId": None}, {"PlayDuration": None},
        {"PlayDuration": "long"}, {"PlayDuration": -5}, {"PlayDuration": 10**15},
    ])
    async def test_broken_rows_are_counted_and_left_out(self, live, importer, emby, broken):  # noqa: F811
        emby.row(**broken)
        emby.row(UserId="ben")
        assert (await importer.check()).unusable == 1
        assert [p["user_id"] for p in await imported(live, importer)] == ["ben"]


class TestBoundary:
    async def test_own_play_with_a_wrong_clock_does_not_set_it(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600, started_at="2000-01-01T00:10:00+00:00")
        emby.row()
        assert len((await importer.check()).plays) == 1

    async def test_broken_rows_after_it_are_not_counted(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600)
        emby.row(START - timedelta(hours=5), PlayDuration=None)
        emby.row(START + timedelta(hours=5), PlayDuration=None)
        assert (await importer.check()).unusable == 1

    async def test_only_what_ended_before_the_first_own_play(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600, started_at=START.isoformat())
        await add_play(live, elapsed=3600, counted=3600, started_at=(START + timedelta(days=9)).isoformat())
        emby.row(START - timedelta(minutes=60), minutes=60, UserId="ann")
        emby.row(START - timedelta(minutes=59), minutes=60, UserId="ben")  # runs past it
        emby.row(START, UserId="ben", ItemId="2")
        emby.row(START + timedelta(days=5), UserId="ann")
        assert [p.user_id for p in (await importer.check()).plays] == ["ann"]

    async def test_play_with_a_part_that_runs_past_it_is_left_out(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600)
        emby.row(START - timedelta(hours=3), minutes=20)
        emby.row(START - timedelta(minutes=10), minutes=20)
        assert (await importer.check()).plays == []

    async def test_play_that_continues_after_it_is_left_out(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600)
        emby.row(START - timedelta(minutes=40), minutes=30)
        emby.row(START + timedelta(minutes=5), minutes=30)
        emby.row(START - timedelta(hours=30), minutes=30, UserId="ben")
        emby.row(START + timedelta(minutes=5), minutes=30, UserId="ben")  # more than a day later
        assert [p.user_id for p in (await importer.check()).plays] == ["ben"]

    async def test_deleting_the_first_own_play_does_not_move_it(self, live, importer, emby):  # noqa: F811
        first = await add_play(live, elapsed=3600, counted=3600)
        await add_play(live, elapsed=3600, counted=3600, started_at=(START + timedelta(days=9)).isoformat())
        emby.row(START)
        await history_db.delete_history(live, first)
        assert (await importer.check()).plays == []
        emby.row(START - timedelta(days=3))
        [play] = [p for p in await imported(live, importer) if p["session_key"] == "playback-reporting"]
        await history_db.delete_history(live, play["id"])  # not an own play
        emby.row(START - timedelta(days=2))
        assert len((await importer.check()).plays) == 1

    async def test_deleting_the_user_of_the_first_own_play_does_not_move_it(
        self, live, importer, emby, sessions, tmp_path  # noqa: F811
    ):
        await add_users(live, "ann", "ben")
        await add_play(live, elapsed=3600, counted=3600, user_id="ann")
        emby.row(START + timedelta(days=1), UserId="ben")
        del emby.users["ann"]
        await RemovedUsers(tmp_path / "empulse.db", "secret", sessions, importer._client).delete("ann")
        assert (await importer.check()).plays == []

    async def test_imported_plays_do_not_move_it(self, live, importer, emby):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600)
        emby.row(START - timedelta(days=2))
        await importer.run()
        emby.row(START - timedelta(days=1), UserId="ben")
        assert (await importer.run()).play_count == 1

    async def test_running_play_is_left_out(self, live, importer, emby):  # noqa: F811
        now = datetime.now(timezone.utc)
        emby.row(now - timedelta(days=30))
        emby.row(now - timedelta(minutes=70), minutes=30)
        emby.row(now - timedelta(minutes=40), minutes=39)
        emby.row(now - timedelta(minutes=40), minutes=39, UserId="ben")
        emby.sessions = [{"Id": "s", "UserId": "ann", "NowPlayingItem": {"Id": "1"}}, {"Id": "idle"}]
        found = {(p.user_id, p.duration_seconds) for p in (await importer.check()).plays}
        assert found == {("ann", 3600), ("ben", 39 * MINUTE)}


class TestPlays:
    async def test_parts_less_than_a_day_apart_are_one_play(self, live, importer, emby):  # noqa: F811
        emby.row(START, minutes=20, paused=5)
        emby.row(START + timedelta(hours=24, minutes=19), minutes=30, paused=1)
        emby.row(START + timedelta(hours=48, minutes=49), minutes=10)  # 24 hours later
        first, second = await imported(live, importer)
        assert (first["duration_seconds"], first["paused_seconds"]) == (44 * MINUTE, 6 * MINUTE)
        assert first["stopped_at"] == "2026-05-02T20:49:00+00:00"
        assert second["duration_seconds"] == 10 * MINUTE

    async def test_other_users_and_items_are_other_plays(self, live, importer, emby):  # noqa: F811
        emby.row()
        emby.row(UserId="ben")
        emby.row(ItemId="2", ItemName="Other")
        assert len(await imported(live, importer)) == 3

    @pytest.mark.parametrize("minutes, count", [(79, 1), (80, 2)])
    async def test_new_play_after_80_percent(self, live, importer, emby, minutes, count):  # noqa: F811
        emby.row(minutes=minutes)
        emby.row(START + timedelta(hours=3), minutes=15)
        assert len(await imported(live, importer)) == count

    async def test_play_time_is_at_most_one_and_a_half_times_the_runtime(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=400)
        [play] = await imported(live, importer)
        assert (play["duration_seconds"], play["percent_complete"], play["watched"]) == (150 * MINUTE, 100, 1)
        assert play["progress_ticks"] == play["runtime_ticks"]

    @pytest.mark.parametrize("minutes, watched", [(79, 0), (80, 1)])
    async def test_watched_from_80_percent(self, live, importer, emby, minutes, watched):  # noqa: F811
        emby.row(minutes=minutes)
        assert [(p["percent_complete"], p["watched"]) for p in await imported(live, importer)] == [(minutes, watched)]

    async def test_progress_is_unknown_without_a_runtime(self, live, importer, emby):  # noqa: F811
        emby.movie("1", "Some Movie", runtime=None)
        emby.row(minutes=60)
        [play] = await imported(live, importer)
        assert (play["percent_complete"], play["watched"], play["duration_seconds"]) == (None, 0, 3600)

    async def test_pause_longer_than_the_play(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=10, paused=11)
        [play] = await imported(live, importer)
        assert (play["duration_seconds"], play["paused_seconds"]) == (0, 600)

    async def test_transcode(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=1)
        emby.row(START + timedelta(minutes=1), minutes=50, PlaybackMethod="Transcode (v:h264 a:direct)",
                 TranscodeReasons="AudioCodecNotSupported ContainerNotSupported", DeviceName="TV")
        [play] = await imported(live, importer)  # the longest part describes the play
        assert (play["play_method"], play["device_name"]) == ("Transcode", "TV")
        assert play["stream_kind"] == "VideoTranscode"
        assert (play["video_decision"], play["transcode_video_codec"]) == ("Transcode", "h264")
        assert (play["audio_decision"], play["transcode_audio_codec"]) == ("Direct Stream", None)
        reasons = await stats_db.get_transcode_reasons_by_client(live, EVERYONE, Period.last(30, now=START))
        assert reasons["counts"] == {"Audio codec not supported": [1], "Container not supported": [1]}

    @pytest.mark.parametrize("method, kind", [
        ("Transcode (v:direct a:aac)", "AudioTranscode"), ("Transcode (v:direct a:direct)", "Remux"),
        ("Transcode", "Transcode"), ("DirectStream", "DirectStream"), ("DirectPlay", "DirectPlay"),
    ])
    async def test_stream_kind(self, live, importer, emby, method, kind):  # noqa: F811
        emby.row(PlaybackMethod=method)
        [play] = await imported(live, importer)
        assert play["stream_kind"] == kind

    async def test_play_in_several_parts_keeps_the_most_expensive_kind(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=20, PlaybackMethod="Transcode (v:h264 a:aac)")
        emby.row(START + timedelta(hours=1), minutes=40, PlaybackMethod="DirectPlay", DeviceName="TV")
        [play] = await imported(live, importer)
        assert (play["stream_kind"], play["play_method"], play["device_name"]) == ("VideoTranscode", "Transcode", "TV")

    async def test_unknown_method(self, live, importer, emby):  # noqa: F811
        emby.row(PlaybackMethod="na")
        [play] = await imported(live, importer)
        assert play["play_method"] is None


class TestNames:
    def names(self, play):
        return tuple(play[k] for k in (
            "item_name", "series_name", "series_id", "season_number", "episode_number", "year", "runtime_ticks"))

    @pytest.mark.parametrize("name", [
        "The Show - s01e02 - Second",
        "The Show - s01e02 - TBA",  # got its title later
        "Old Show - s01e02 - Second",  # the series was renamed
    ])
    async def test_episode_from_emby(self, live, importer, emby, name):  # noqa: F811
        emby.episode("5", "The Show", 1, 2, "Second")
        emby.row(ItemId="5", ItemType="Episode", ItemName=name)
        [play] = await imported(live, importer)
        assert self.names(play) == ("Second", "The Show", "900", 1, 2, 2020, 27_000_000_000)

    @pytest.mark.parametrize("in_emby", [None, ("Other", 1, 2, "Pilot"), ("Other", 3, 4, "Else")])
    async def test_episode_from_the_plugin(self, live, importer, emby, in_emby):  # noqa: F811
        if in_emby:
            emby.episode("5", *in_emby)
        emby.row(ItemId="5", ItemType="Episode", ItemName="A - B - s01e02 - Part - s1")
        [play] = await imported(live, importer)
        assert self.names(play) == ("Part - s1", "A - B", None, 1, 2, None, 0)
        assert play["percent_complete"] is None

    async def test_episode_without_numbers(self, live, importer, emby):  # noqa: F811
        emby.row(ItemId="5", ItemType="Episode", ItemName="The Show - se - Special")
        [play] = await imported(live, importer)
        assert self.names(play)[:5] == ("Special", "The Show", None, None, None)

    async def test_special_without_numbers_is_not_another_special(self, live, importer, emby):  # noqa: F811
        emby.episode("5", "The Show", None, None, "Reunion")
        emby.row(ItemId="5", ItemType="Episode", ItemName="The Show - se - Bloopers")
        emby.row(ItemId="5", ItemType="Episode", ItemName="The Show - se - Reunion", UserId="ben")
        found = {p["user_id"]: self.names(p) for p in await imported(live, importer)}
        assert found["ann"] == ("Bloopers", "The Show", None, None, None, None, 0)
        assert found["ben"] == ("Reunion", "The Show", "900", None, None, 2020, 27_000_000_000)

    async def test_id_that_belongs_to_another_movie_now(self, live, importer, emby):  # noqa: F811
        emby.row(ItemName="Gone Movie")
        [play] = await imported(live, importer)
        assert self.names(play) == ("Gone Movie", None, None, None, None, None, 0)

    async def test_music(self, live, importer, emby):  # noqa: F811
        emby.movie("7", "Song", 200, Type="Audio")
        emby.row(ItemId="7", ItemType="Audio", ItemName="Artist - Song (Album)", minutes=3)
        [play] = await imported(live, importer)
        assert (play["item_name"], play["item_type"], play["percent_complete"]) == ("Song", "Audio", 90)

    async def test_missing_name(self, live, importer, emby):  # noqa: F811
        emby.row(ItemId="5", ItemName=None)
        [play] = await imported(live, importer)
        assert play["item_name"] is None


class TestLeftOut:
    async def test_live_tv_and_removed_users(self, live, importer, emby):  # noqa: F811
        emby.row()
        for item_type in ("TvChannel", "Program"):
            emby.row(ItemType=item_type, ItemId=item_type)
        emby.row(UserId="gone")
        emby.row(UserId="gone", ItemType="TvChannel", ItemId="8")
        emby.row(START + timedelta(hours=2), UserId="gone")
        emby.row(ItemType="MusicVideo", ItemId="9")
        found = await importer.check()
        assert (found.live_tv_plays, found.removed_user_plays, len(found.plays)) == (2, 2, 2)
        assert {p["item_type"] for p in await imported(live, importer)} == {"Movie", "MusicVideo"}

    async def test_short_plays_are_in_the_history_but_do_not_count(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=9)
        emby.row(UserId="ben", minutes=10)
        assert (await importer.check()).too_short == 1
        assert len(await imported(live, importer)) == 2
        assert await stats_db.get_total_plays(live, EVERYONE) == 1


class TestImport:
    async def test_backup_is_from_before(self, live, importer, emby, tmp_path):  # noqa: F811
        emby.row()
        await importer.run()
        [backup] = backups(tmp_path)
        validate_backup(backup)
        saved = sqlite3.connect(backup / "database.sqlite3")
        assert saved.execute("SELECT COUNT(*) FROM history").fetchone() == (0,)
        saved.close()

    async def test_no_backup_no_import(self, live, importer, emby, monkeypatch):  # noqa: F811
        def full_disk(*args):
            raise OSError("full")

        emby.row()
        monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
        with pytest.raises(ChangeError, match="backup failed"):
            await importer.run()
        assert await plays(live) == []

    async def test_plays_and_origins_are_saved_together(self, live, importer, emby):  # noqa: F811
        emby.row()
        await live.execute("DROP TABLE play_origins")
        await live.execute(
            "CREATE TABLE play_origins (origin TEXT, history_id INTEGER, user_id TEXT, imported_at TEXT CHECK (0))")
        await live.commit()
        with pytest.raises(ChangeError, match="nothing was changed"):
            await importer.run()
        assert await plays(live) == []

    async def test_second_import_adds_nothing(self, live, importer, emby, tmp_path):  # noqa: F811
        emby.row(minutes=20)
        emby.row(START + timedelta(hours=1), minutes=20)
        emby.row(UserId="ben")
        assert (await importer.run()).play_count == 2
        before, saved = await plays(live), backups(tmp_path)
        assert await importer.run() is None
        assert await plays(live) == before and backups(tmp_path) == saved

    async def test_same_row_twice_in_the_plugin(self, live, importer, emby):  # noqa: F811
        emby.row()
        emby.row()
        [play] = await imported(live, importer)
        assert play["duration_seconds"] == 3600

    async def test_later_import_adds_what_is_missing(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=20)
        await importer.run()
        emby.row(START + timedelta(hours=1), minutes=20)
        assert (await importer.run()).play_count == 1
        assert [p["duration_seconds"] for p in await plays(live)] == [1200, 1200]
        assert [e.play_count for e in await importer.log()] == [1, 1]

    async def test_deleted_play_does_not_come_back(self, live, importer, emby):  # noqa: F811
        emby.row()
        emby.row(UserId="ben")
        first, _ = await imported(live, importer)
        await history_db.delete_history(live, first["id"])
        assert await importer.run() is None
        assert [e.play_count for e in await importer.log()] == [1]
        await importer.remove()
        assert (await importer.run()).play_count == 1  # not even after the import was removed

    async def test_later_play_is_not_merged_into_an_imported_one(self, live, importer, emby, sessions):  # noqa: F811
        ended = datetime.now(timezone.utc) - timedelta(hours=1)
        emby.row(ended - timedelta(minutes=30), minutes=30)
        await importer.run()
        session = EmbySessionInfo(**{
            "Id": "s", "UserId": "ann", "DeviceId": "d", "NowPlayingItem": {"Id": "1", "Name": "Some Movie"},
            "PlayState": {"PositionTicks": 18_000_000_000}})
        processor = ActivityProcessor(sessions, lambda: live)
        await processor.process_sessions([session])
        await processor.process_sessions([])
        first, second = await plays(live)
        assert first["duration_seconds"] == 1800 and second["duration_seconds"] == 0

    async def test_counts_in_statistics_and_review(self, live, importer, emby):  # noqa: F811
        await add_users(live, "ann")
        emby.row(minutes=60)
        await importer.run()
        assert (await users_db.get_user(live, "ann"))["total_plays"] == 1
        period = Period.last(30, now=START)
        assert sum(d["plays"] for d in await stats_db.get_plays_per_day(live, EVERYONE, period)) == 1
        assert await review_db.get_review_years(live, "ann") == [2026]

    async def test_completion_chart_leaves_out_unknown_progress(self, live, importer, emby):  # noqa: F811
        emby.row(minutes=90)
        emby.row(ItemId="5", ItemName="Gone")
        await importer.run()
        assert await stats_db.get_completion_breakdown(live, EVERYONE, Period.last(30, now=START)) == [
            {"range": "75-100%", "plays": 1}]

    async def test_deleting_a_removed_user_deletes_the_origins(
        self, live, importer, emby, sessions, tmp_path  # noqa: F811
    ):
        await add_users(live, "ann", "ben")
        emby.row()
        emby.row(START - timedelta(days=9))
        emby.row(UserId="ben")
        first, *_ = await imported(live, importer)
        await history_db.delete_history(live, first["id"])
        del emby.users["ann"]
        await RemovedUsers(tmp_path / "empulse.db", "secret", sessions, importer._client).delete("ann")
        assert [r["user_id"] for r in await live.execute_fetchall("SELECT * FROM play_origins")] == ["ben"]

    async def test_migration_runs_twice(self, live):  # noqa: F811
        await live.execute("DROP TABLE play_origins")
        for _ in range(2):
            await database._apply_schema(live)
        assert not await live.execute_fetchall("SELECT * FROM play_origins")


class TestRemove:
    async def test_removes_all_imported_plays_only(self, live, importer, emby, tmp_path):  # noqa: F811
        await add_play(live, elapsed=3600, counted=3600)
        [own] = await plays(live)
        emby.row(START - timedelta(days=3))
        await importer.run()
        emby.row(START - timedelta(days=2), UserId="ben")
        await importer.run()
        assert await importer.remove() == 2
        assert await plays(live) == [own]
        assert await importer.log() == [] and len(backups(tmp_path)) == 1
        assert (await importer.run()).play_count == 2

    async def test_nothing_to_remove(self, importer, tmp_path):
        assert await importer.remove() is None
        assert backups(tmp_path) == []


async def test_recent_check_is_remembered_until_a_change(importer, emby):
    emby.row()
    assert len((await importer.recent_check()).plays) == 1
    emby.row(UserId="ben")
    assert len((await importer.recent_check()).plays) == 1
    await importer.run()
    assert (await importer.recent_check()).plays == []
    await importer.remove()
    assert len((await importer.recent_check()).plays) == 2


async def test_failed_check_is_not_remembered(importer, emby):
    emby.answer = httpx.Response(404)
    with pytest.raises(ChangeError):
        await importer.recent_check()
    emby.answer = None
    emby.row()
    assert len((await importer.recent_check()).plays) == 1


ORIGIN = {"origin": "http://test"}


@pytest.fixture
def service(client):  # noqa: F811
    """The page with a stand-in for the import, which the classes above test."""
    client._test_app.state.playback_import = found = AsyncMock()
    found.check.return_value = found.recent_check.return_value = preview()
    found.log.return_value = []
    return found


def play(user="ann", name="Ann", start=START, minutes=60):
    row = PlaybackReportingRow(row_id=1, started_at=None, **dict.fromkeys(COLUMNS) | {"UserId": user, "ItemId": "1"})
    part = _Part("o", start, start + timedelta(minutes=minutes), minutes * MINUTE, 0, row)
    return ImportablePlay(None, name, [part])


def preview(*found, live_tv=0, removed_user=0, unusable=0):
    return ImportCheck(list(found), live_tv, removed_user, unusable)


async def as_viewer(client):  # noqa: F811
    await add_users(client._test_db, "ann", enabled=1)
    client.cookies.set(COOKIE_NAME, await add_login(client._test_db, "ann"))


def text(response):
    return " ".join(re.sub(r"<[^>]*>", " ", html.unescape(response.text)).split())


class TestDashboard:
    URL = "/api/playback-import/timeline"

    async def test_panel_loads_later_and_after_the_review_banner(self, client, service, monkeypatch):  # noqa: F811
        monkeypatch.setattr("empulse.web.router.review_banner", AsyncMock(return_value={"year": 2026, "url": "/reviews"}))
        page = (await client.get("/")).text
        assert 0 < page.index('id="review-banner"') < page.index(f'hx-get="{self.URL}"') < page.index("Activity</h2>")
        service.recent_check.assert_not_called()

    async def test_panel_is_gone_after_an_import(self, client, service):  # noqa: F811
        db = client._test_db
        history_id = await add_play(db, elapsed=3600, counted=3600)
        await db.execute("INSERT INTO play_origins VALUES ('o', ?, 'ann', 'now')", [history_id])
        await db.commit()
        assert self.URL not in (await client.get("/")).text

    async def test_not_for_viewers_or_without_a_database_file(self, client, service):  # noqa: F811
        del client._test_app.state.playback_import
        assert self.URL not in (await client.get("/")).text
        client._test_app.state.playback_import = service
        await as_viewer(client)
        assert self.URL not in (await client.get("/")).text

    async def test_timeline(self, client, service):  # noqa: F811
        today = datetime.now(timezone.utc).replace(hour=0, minute=1, second=0, microsecond=0)
        await add_play(client._test_db, elapsed=3600, counted=3600, started_at=today.isoformat())
        service.recent_check.return_value = preview(
            play(start=today - timedelta(days=2)), play("ben", "Ben", today - timedelta(days=2), 90),
            play(start=today - timedelta(days=1), minutes=9))
        r = await client.get(self.URL)
        shown = text(r)
        assert "Import from Playback Reporting" in shown
        assert "Plays 3" in shown and "Watch Time 2h 39m" in shown and "Users 2" in shown
        assert 'href="/settings?import=review#playback-import"' in r.text and "hx-post" not in r.text
        days = json.loads(html.unescape(re.search(r'data-days="([^"]*)"', r.text)[1]))
        # Like every statistic, the bars leave out plays under 10 minutes
        assert [(d["imported"], d["own"]) for d in days] == [(2, 0), (0, 0), (0, 1)]
        assert days[-1]["date"] == today.date().isoformat()

    async def test_timeline_covers_more_than_a_year(self, client, service):  # noqa: F811
        start = datetime.now(timezone.utc) - timedelta(days=500)
        service.recent_check.return_value = preview(play(start=start))
        r = await client.get(self.URL)
        days = json.loads(html.unescape(re.search(r'data-days="([^"]*)"', r.text)[1]))
        assert len(days) == 501 and days[0]["imported"] == 1

    async def test_nothing_is_shown_without_plays_or_plugin(self, client, service):  # noqa: F811
        assert (await client.get(self.URL)).status_code == 204
        service.recent_check.side_effect = ChangeError("Playback Reporting is not installed in Emby.")
        assert (await client.get(self.URL)).status_code == 204


class TestSettings:
    async def test_card(self, client, service):  # noqa: F811
        page = (await client.get("/settings")).text
        assert (
            "Adds plays from before you installed Empulse. By default, the plugin deletes plays after 3 months."
        ) in page
        assert page.index("Data Management") < page.index('id="playback-import"')
        assert "check?recent=1" not in page

    async def test_check_is_done_when_coming_from_the_dashboard(self, client, service):  # noqa: F811
        page = (await client.get("/settings?import=review")).text
        assert re.search(r'hx-get="/api/playback-import/check\?recent=1"\s+hx-trigger="load"', page)
        await client.get("/api/playback-import/check?recent=1")
        service.recent_check.assert_awaited_once()
        service.check.assert_not_called()

    async def test_check(self, client, service):  # noqa: F811
        service.check.return_value = preview(
            play(), play(start=START + timedelta(days=3)), play("ben", "B<b>en", minutes=5),
            live_tv=11, removed_user=31, unusable=2)
        r = await client.get("/api/playback-import/check")
        shown = text(r)
        assert "3 plays can be imported, 2h 5m in total." in shown
        assert "1 play is under 10 minutes and does not count in statistics." in shown
        assert "42 plays are left out, 31 from users no longer in Emby and 11 from Live TV." in shown
        assert "2 rows of the plugin are damaged and left out." in shown
        assert "Ann 2 2h 0m 2026-05-01 2026-05-04" in shown and "B&lt;b&gt;en" in r.text
        assert 'hx-confirm="Import 3 plays?"' in r.text

    async def test_nothing_to_import(self, client, service):  # noqa: F811
        service.check.return_value = preview(live_tv=1)
        r = await client.get("/api/playback-import/check")
        assert text(r) == "No plays to import. 1 play from Live TV is left out."
        assert "hx-post" not in r.text

    async def test_import_and_remove(self, client, service):  # noqa: F811
        url = "/api/playback-import/imports"
        entry = ImportEntry("2026-06-01T10:00:00+00:00", 766, "2026-03-01T10:00:00+00:00", "2026-05-31T10:00:00+00:00")
        service.run.return_value = entry
        r = await client.post(url, headers=ORIGIN)
        assert text(r) == "766 plays imported." and r.headers["HX-Trigger"] == "playback-import-changed"
        service.run.return_value = None
        assert text(await client.post(url, headers=ORIGIN)) == "No plays to import."

        assert text(await client.get(url)) == "No imports yet."
        service.log.return_value = [entry]
        r = await client.get(url)
        assert text(r) == "2026-06-01 10:00: 766 plays, 2026-03-01 to 2026-05-31 Remove import"
        assert 'hx-confirm="Remove all imported plays?' in r.text

        service.remove.return_value = 766
        assert text(await client.delete(url, headers=ORIGIN)) == "766 plays removed."
        service.remove.return_value = None
        assert text(await client.delete(url, headers=ORIGIN)) == "No imported plays to remove."

    async def test_errors_are_shown(self, client, service):  # noqa: F811
        for method in (service.check, service.run, service.remove):
            method.side_effect = ChangeError("Emby could not be reached.")
        for method, path in (("GET", "check"), ("POST", "imports"), ("DELETE", "imports")):
            r = await client.request(method, f"/api/playback-import/{path}", headers=ORIGIN)
            assert r.status_code == 200 and '<p class="error">Emby could not be reached.</p>' in r.text

    async def test_admins_only(self, client, service):  # noqa: F811
        await as_viewer(client)
        for method, path in (
            ("GET", "timeline"), ("GET", "check"), ("GET", "imports"), ("POST", "imports"), ("DELETE", "imports"),
        ):
            r = await client.request(method, f"/api/playback-import/{path}", headers=ORIGIN)
            assert r.status_code == 403, path
        assert not service.method_calls


class TestHistoryDetails:
    async def detail(self, client, imported, **extra):  # noqa: F811
        db = client._test_db
        history_id = await add_play(db, elapsed=3600, counted=3600, **extra)
        if imported:
            await db.execute("INSERT INTO play_origins VALUES (?, ?, 'u1', 'now')", [str(history_id), history_id])
            await db.commit()
        return text(await client.get(f"/api/history-detail/{history_id}"))

    async def test_imported_play(self, client):  # noqa: F811
        shown = await self.detail(client, True, percent_complete=83.5)
        assert "Imported from Playback Reporting" in shown and "≈ 83.5%" in shown
        shown = await self.detail(client, True, percent_complete=None)
        assert "Progress unknown" in shown and "≈" not in shown and "None" not in shown

    async def test_own_play(self, client):  # noqa: F811
        shown = await self.detail(client, False, percent_complete=83.5)
        assert "Imported" not in shown and "≈" not in shown and "83.5%" in shown

    async def test_table_does_not_change(self, client):  # noqa: F811
        await self.detail(client, True, percent_complete=None)
        r = await client.get("/api/history-table")
        assert r.status_code == 200 and "Some Movie" in r.text and "Imported" not in r.text


def test_both_pages_use_the_shared_chart_code():
    templates = database.Path(database.__file__).parent / "templates"
    graphs = (templates / "graphs.html").read_text()
    for name in ("tooltipConfig", "baseOpts", "barScales", "legendOpts", "soften"):
        assert f"function {name}(" not in graphs
        assert f"function {name}(" in (templates.parent / "static/js/app.js").read_text()
