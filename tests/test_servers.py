"""Which server a play, user, library and ID belongs to."""

import sqlite3
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from empulse import database
from empulse.activity.poller import SessionPoller
from empulse.activity.processor import ActivityProcessor
from empulse.activity.session_state import SessionStateTracker
from empulse.db import libraries as libraries_db, servers as servers_db, users as users_db
from empulse.emby.client import EmbyClient, EmbyImageError
from empulse.emby.server import EmbyServer, KnownServer, ServerUsers, UnknownServerError
from empulse.playback_import import PlaybackImport
from tests.test_play_time_repair import live, sessions  # noqa: F401
from tests.test_web import client as web  # noqa: F401


def answers(*user_ids, is_complete=True):
    """What an Emby server with these users says when it is asked for them."""
    async def load():
        return ServerUsers(list(user_ids), is_complete)
    return load


async def add_user(db, user_id, server_id=None):
    await users_db.upsert_user(db, {"is_first_server": True,
        "emby_user_id": user_id, "username": user_id.title(), "is_admin": 0, "thumb_url": None,
        "last_seen": None, "server_id": server_id,
    })


async def rows(db, sql):
    return [tuple(r) for r in await db.execute_fetchall(sql)]


class TestRecognise:
    async def test_server_of_a_new_database_keeps_its_ids(self, db):
        assert await servers_db.recognise(db, "A", answers("ann")) == KnownServer(1, "")

    async def test_further_servers_get_a_prefix_that_stays(self, db):
        await servers_db.recognise(db, "A", answers("ann"))
        await add_user(db, "ann", "A")
        assert await servers_db.recognise(db, "B", answers("zoe")) == KnownServer(2, "s2-")
        await add_user(db, "s2-zoe", "B")
        assert await servers_db.recognise(db, "C", answers("kim")) == KnownServer(3, "s3-")
        # In any order, as after a change of the config
        assert await servers_db.recognise(db, "B", answers("zoe")) == KnownServer(2, "s2-")
        assert await servers_db.recognise(db, "A", answers("ann")) == KnownServer(1, "")

    async def test_known_server_is_not_asked_for_its_users(self, db):
        await servers_db.recognise(db, "A", answers("ann"))

        async def fail():
            raise AssertionError("asked")
        assert (await servers_db.recognise(db, "A", fail)).number == 1

    async def test_users_from_before_server_ids_were_stored_show_the_known_server(self, db):
        await add_user(db, "ann")
        assert (await servers_db.recognise(db, "A", answers("ann", "ben"))).id_prefix == ""

    async def test_other_server_connected_after_the_update(self, db):
        """Its IDs must not meet those of a server that was never identified."""
        await add_user(db, "ann")
        assert await servers_db.recognise(db, "B", answers("zoe")) == KnownServer(2, "s2-")
        await add_user(db, "s2-zoe", "B")
        assert (await servers_db.recognise(db, "A", answers("ann"))).id_prefix == ""

    @pytest.mark.parametrize("server, raw, stored", [("A", "ann", "ann"), ("B", "zoe", "s2-zoe")])
    async def test_same_users_with_a_new_server_id_are_the_same_server(self, db, server, raw, stored):
        await servers_db.recognise(db, "A", answers("ann"))
        await add_user(db, "ann", "A")
        await servers_db.recognise(db, "B", answers("zoe"))
        await add_user(db, "s2-zoe", "B")
        before = await servers_db.recognise(db, server, answers())
        assert await servers_db.recognise(db, "new", answers(raw)) == before
        assert await rows(db, f"SELECT server_id FROM users WHERE emby_user_id = '{stored}'") == [("new",)]
        assert await rows(db, "SELECT COUNT(*) FROM servers") == [(2,)]

    @pytest.mark.parametrize("known_server", [None, "A"])
    async def test_someone_new_is_no_proof_while_emby_does_not_list_its_users(self, db, known_server):
        """It can be the known server with a new ID as well as another one."""
        if known_server:
            await servers_db.recognise(db, known_server, answers("ann"))
        await add_user(db, "ann", known_server)
        before = await rows(db, "SELECT * FROM servers")
        with pytest.raises(UnknownServerError):
            await servers_db.recognise(db, "new", answers("zoe", is_complete=False))
        assert await rows(db, "SELECT * FROM servers") == before
        assert await servers_db.recognise(db, "new", answers("ann", is_complete=False)) == KnownServer(1, "")

    async def test_first_login_in_a_new_database_is_enough(self, db):
        assert await servers_db.recognise(db, "A", answers("zoe", is_complete=False)) == KnownServer(1, "")

    async def test_without_users_nothing_is_decided(self, db):
        with pytest.raises(UnknownServerError):
            await servers_db.recognise(db, "A", answers())
        assert await rows(db, "SELECT * FROM servers") == []


def old_database(path):
    """As the release before servers were recorded wrote it, with plays of two servers and an unknown one."""
    with sqlite3.connect(path) as db:
        db.executescript(database.SCHEMA)
        db.executescript("""
            DROP VIEW counted_plays; DROP VIEW recorded_plays; DROP VIEW current_history;
            DROP INDEX idx_history_plays_by_time; DROP INDEX idx_history_plays_by_user;
            DROP INDEX idx_history_plays_by_type;
            DROP TABLE servers;
            ALTER TABLE history DROP COLUMN server_id;
            ALTER TABLE libraries DROP COLUMN server_id;
            CREATE INDEX idx_history_plays_by_time ON history(started_at, duration_seconds);
            INSERT INTO users (emby_user_id, server_id, presence)
                VALUES ('old', 'A', 'other_server'), ('ann', 'B', 'present'), ('nil', NULL, 'other_server');
            INSERT INTO libraries (emby_library_id, name) VALUES ('5', 'Movies');
            INSERT INTO history (id, session_key, user_id, item_id, started_at, stopped_at) VALUES
                (1, 's', 'ann', '10', '2026-01-01', '2026-01-01'),
                (2, 'playback-reporting', 'ann', '11', '2025-01-01', '2025-01-01'),
                (3, 's', 'old', '10', '2024-01-01', '2024-01-01'),
                (4, 's', 'nil', '10', '2024-01-01', '2024-01-01'),
                (5, 's', 'gone', '10', '2024-01-01', '2024-01-01');
            INSERT INTO play_origins VALUES ('x', 2, 'ann', '2026-01-02');
        """)


@pytest.fixture
async def updated(tmp_path, monkeypatch):
    path = tmp_path / "empulse.db"
    old_database(path)
    monkeypatch.setattr(database.settings, "db_path", str(path))
    monkeypatch.setattr(database, "_db", None)
    yield path
    await database.close_db()


class TestMigration:
    async def test_plays_get_the_server_of_their_user(self, updated):
        for _ in range(2):
            await database.init_db()
            db = database.get_db()
            # The connected server comes first. Both used their IDs without a prefix before.
            assert await rows(db, "SELECT id, emby_id, id_prefix FROM servers ORDER BY id") == [
                (1, "B", ""), (2, "A", "")]
            assert await rows(db, "SELECT id, user_id, item_id, server_id FROM history ORDER BY id") == [
                (1, "ann", "10", 1), (2, "ann", "11", 1), (3, "old", "10", 2), (4, "nil", "10", None),
                (5, "gone", "10", None)]
            assert await rows(db, "SELECT id, server_id FROM current_history WHERE id = 3") == [(3, 2)]

    async def test_indexes_cover_the_server(self, updated):
        await database.init_db()
        for name in ("time", "user", "type"):
            columns = await rows(database.get_db(), f"PRAGMA index_info(idx_history_plays_by_{name})")
            assert "server_id" in [c[2] for c in columns]

    async def test_indexes_are_not_built_again(self, updated):
        await database.init_db()
        before = await rows(database.get_db(), "SELECT name, rootpage FROM sqlite_master WHERE type = 'index'")
        await database.init_db()
        assert await rows(
            database.get_db(), "SELECT name, rootpage FROM sqlite_master WHERE type = 'index'") == before

    async def test_plays_follow_once_the_server_of_their_user_is_known(self, updated):
        """After an update from a release that did not store it, with Emby unreachable at the start."""
        with sqlite3.connect(updated) as old:
            old.execute("UPDATE users SET server_id = NULL")
        await database.init_db()
        db = database.get_db()
        assert await rows(db, "SELECT DISTINCT server_id FROM history") == [(None,)]
        # "gone" is new to the database, but played before
        for user in ("ann", "gone"):
            await SessionPoller(await connect(db, FakeEmby("B", user)), None, None)._sync_metadata()
        assert await rows(db, "SELECT id FROM history WHERE server_id = 1 ORDER BY id") == [
            (1,), (2,), (3,), (4,), (5,)]


MOVIE = {"Id": "10", "Name": "Heat", "Type": "Movie", "ParentId": "5", "RunTimeTicks": 60_000_000_000}
EPISODE = {"Id": "11", "Name": "Pilot", "Type": "Episode", "SeriesId": "12", "SeasonId": "13", "SeriesName": "Show"}


class FakeEmby:
    """Answers like Emby, which knows nothing of prefixes."""

    def __init__(self, server_id="B", user="zoe"):
        self.server_id, self.user = server_id, user
        self.down = False
        self.rejects_key = False
        self.playing = MOVIE
        self.requests = []

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError("down")
        path, query = request.url.path, dict(request.url.params)
        self.requests.append((path, query))
        if path == "/System/Info/Public":
            return httpx.Response(200, json={"Id": self.server_id})
        if path == "/Users/AuthenticateByName":
            return httpx.Response(200, json={"User": {"Id": self.user, "Name": "Zoe"}, "ServerId": self.server_id})
        if path == "/user_usage_stats/submit_custom_query":
            row = {
                "row_id": "1", "started_at": "2026-01-01 10:00:00", "DateCreated": "x", "UserId": self.user,
                "ItemId": "10", "ItemType": "Movie", "ItemName": "Heat", "PlaybackMethod": "DirectPlay",
                "ClientName": "", "DeviceName": "", "PlayDuration": "60", "PauseDuration": "0",
                "RemoteAddress": "", "TranscodeReasons": "",
            }
            return httpx.Response(200, json={"colums": list(row), "results": [list(row.values())]})
        if self.rejects_key and "/Images/" not in path:
            return httpx.Response(401)
        if "/Images/" in path:
            return httpx.Response(200, content=b"poster", headers={"content-type": "image/jpeg"})
        return httpx.Response(200, json={
            "/System/Info": {"ServerName": "Den", "Id": self.server_id},
            "/Users": [{"Id": self.user, "Name": "Zoe", "ServerId": self.server_id}],
            "/Library/VirtualFolders": [{"Id": "5", "Name": "Movies", "CollectionType": "movies"}],
            "/Items": {"Items": [MOVIE, EPISODE], "TotalRecordCount": 2},
            "/Sessions": [{
                "Id": "sess", "UserId": self.user, "UserName": "Zoe", "DeviceId": "d", "NowPlayingItem": self.playing,
            }, {"Id": "idle"}],
        }[path])

    def asked(self, path):
        return [query for asked, query in self.requests if asked == path]


@pytest.fixture
def emby():
    return FakeEmby()


async def connect(db, emby, api_key="key"):
    async def recognise(*args):
        return await servers_db.recognise(db, *args)
    client = EmbyClient(EmbyServer("http://emby:8096", api_key), recognise)
    await client.close()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(emby))
    return client


@pytest.fixture
async def further(db, emby):
    """A client of a server that this database meets second, so that its IDs get the prefix s2-."""
    await servers_db.recognise(db, "A", answers("ann"))
    await add_user(db, "ann", "A")
    client = await connect(db, emby)
    yield client
    await client.close()


class TestIdsOfAFurtherServer:
    async def test_ids_from_emby_get_the_prefix(self, further):
        [session, idle] = await further.get_sessions()
        assert (session.id, session.user_id, session.now_playing_item.id) == ("sess", "s2-zoe", "s2-10")
        assert idle.user_id is None
        assert [u.id for u in await further.get_users()] == ["s2-zoe"]
        assert [lib.id for lib in await further.get_libraries()] == ["s2-5"]
        assert await further.get_random_poster_ids(5) == ["s2-10", "s2-11"]
        assert (await further.authenticate_user("Zoe", "x"))["user_id"] == "s2-zoe"
        [row] = await further.get_playback_reporting_rows(datetime.now(timezone.utc))
        assert (row.user_id, row.item_id) == ("s2-zoe", "s2-10")

    async def test_items_get_it_on_all_their_ids(self, further):
        movie = {**MOVIE, "Id": "s2-10", "ParentId": "s2-5"}
        episode = {**EPISODE, "Id": "s2-11", "SeriesId": "s2-12", "SeasonId": "s2-13"}
        assert await further.get_item("s2-10") == movie
        assert await further.get_recently_added() == [movie, episode]
        assert await further.get_all_movies() == [movie, episode]
        assert (await further.get_catalog_page())["items"] == [movie, episode]
        assert await further.get_items_by_id(["s2-11"], "Episode") == [episode]
        assert [i.series_id for i in await further.get_played_items(["s2-11"])] == [None, "s2-12"]

    async def test_emby_is_asked_without_it(self, further, emby):
        await further.get_item("s2-10")
        await further.get_items_by_id(["s2-10", "s2-11"], None)
        await further.get_library_item_count("s2-5")
        await further.get_catalog_page(parent_id="s2-5")
        asked = emby.asked("/Items")
        assert [q.get("Ids") for q in asked[:2]] == ["10", "10,11"]
        assert [q.get("ParentId") for q in asked[2:]] == ["5", "5"]
        assert (await further.get_item_image("s2-10", "Primary", 80)).content == b"poster"
        assert (await further.get_user_image("s2-zoe", 80)).content == b"poster"
        assert [path for path, _ in emby.requests[-2:]] == ["/Items/10/Images/Primary", "/Users/zoe/Images/Primary"]

    @pytest.mark.parametrize("has_prefix, foreign", [(True, "10"), (True, "s3-10"), (True, "s22-10"), (False, "s2-10")])
    async def test_emby_is_not_asked_for_ids_of_another_server(self, db, emby, has_prefix, foreign):
        if has_prefix:
            await servers_db.recognise(db, "A", answers("ann"))
            await add_user(db, "ann", "A")
        client = await connect(db, emby)
        assert await client.get_item(foreign) == {}
        assert await client.get_items_by_id([foreign], None) == []
        assert await client.get_library_item_count(foreign) == 0
        assert await client.get_catalog_page(parent_id=foreign) == {"items": [], "total": 0}
        assert await client.get_item_image(foreign, "Primary", 80) is None
        assert await client.get_user_image(foreign, 80) is None
        assert {path for path, _ in emby.requests} <= {"/System/Info/Public", "/Users"}


class TestConnection:
    async def test_ids_of_a_server_without_prefix_stay_as_they_are(self, db, emby):
        client = await connect(db, emby)
        assert await client.get_item("10") == MOVIE
        assert (await client.get_sessions())[0].server_number == 1

    async def test_nothing_is_decided_while_emby_is_unreachable(self, db, emby):
        client = await connect(db, emby)
        emby.down = True
        with pytest.raises(httpx.ConnectError):
            await client.get_sessions()
        with pytest.raises(EmbyImageError):
            await client.get_item_image("10", "Primary", 80, retries=0)
        assert await rows(db, "SELECT * FROM servers") == []
        emby.down = False
        assert (await client.get_sessions())[0].user_id == "zoe"

    @pytest.mark.parametrize("api_key", ["", "rejected"])
    async def test_login_while_emby_does_not_list_its_users(self, db, emby, api_key):
        """Someone new has to wait until the server is known, by a known user or a working key."""
        await add_user(db, "ann")
        emby.rejects_key = True
        client = await connect(db, emby, api_key)
        with pytest.raises(UnknownServerError):
            await client.authenticate_user("Zoe", "x")
        emby.user = "ann"
        assert (await client.authenticate_user("Ann", "x"))["user_id"] == "ann"
        emby.user = "zoe"
        assert (await client.authenticate_user("Zoe", "x"))["user_id"] == "zoe"

    async def test_new_server_id_is_noticed_before_users_are_compared(self, db, further, emby):
        """Deleting a removed user stores the server IDs of all users."""
        await users_db.mark_and_log_out_removed_users(db, await further.get_users())
        await add_user(db, "s2-zoe", "B")
        emby.server_id = "new"
        await users_db.mark_and_log_out_removed_users(db, await further.get_users())
        assert await rows(db, "SELECT id, emby_id FROM servers") == [(1, "A"), (2, "new")]
        assert await rows(db, "SELECT emby_user_id, server_id FROM users ORDER BY id") == [
            ("ann", "A"), ("s2-zoe", "new")]

    async def test_other_server_that_rejects_the_key_is_not_asked_for_old_ids(self, db, emby):
        client = await connect(db, emby)
        poller = SessionPoller(client, ActivityProcessor(SessionStateTracker(), lambda: db), None)
        await poller._poll()
        await add_user(db, "zoe", "B")
        emby.server_id, emby.rejects_key = "C", True
        with pytest.raises(httpx.HTTPStatusError):
            await poller._poll()
        with pytest.raises(EmbyImageError):
            await client.get_item_image("10", "Primary", 80, retries=0)

    async def test_other_server_at_the_same_address(self, db, emby, monkeypatch):
        """Emby can only be replaced while it is down, so the poller asks again after a failure."""
        monkeypatch.setattr(database, "_db", db)
        poller = SessionPoller(await connect(db, emby), ActivityProcessor(SessionStateTracker(), lambda: db), None)
        await poller._sync_metadata()
        await poller._poll()
        emby.down = True
        with pytest.raises(httpx.ConnectError):
            await poller._poll()
        emby.down, emby.server_id, emby.user = False, "C", "kim"
        await poller._poll()
        assert await rows(db, "SELECT user_id, item_id, server_id FROM history ORDER BY id") == [
            ("zoe", "10", 1), ("s2-kim", "s2-10", 2)]


async def test_poller_records_the_server(db, further, monkeypatch):
    monkeypatch.setattr(database, "_db", db)
    poller = SessionPoller(further, ActivityProcessor(SessionStateTracker(), lambda: db), AsyncMock())
    await poller._sync_metadata()
    await poller._poll()
    assert await rows(db, "SELECT user_id, item_id, server_id FROM history") == [("s2-zoe", "s2-10", 2)]
    assert await rows(db, "SELECT emby_library_id, server_id FROM libraries") == [("s2-5", 2)]
    assert await rows(db, "SELECT emby_user_id, server_id, presence FROM users ORDER BY id") == [
        ("ann", "A", "other_server"), ("s2-zoe", "B", "present")]


async def test_import_records_the_server(live, sessions, emby, tmp_path):  # noqa: F811
    await servers_db.recognise(live, "A", answers("ann"))
    await add_user(live, "ann", "A")
    client = await connect(live, emby)
    await PlaybackImport(tmp_path / "empulse.db", "secret", sessions, client).run()
    assert await rows(live, "SELECT user_id, item_id, item_name, year, server_id FROM history") == [
        ("s2-zoe", "s2-10", "Heat", None, 2)]
    await client.close()


@pytest.mark.parametrize("password, location", [("x", "/login?error=unknown_server"), ("testpass", "/")])
async def test_login_on_an_unknown_server(web, monkeypatch, password, location):  # noqa: F811
    monkeypatch.setattr("empulse.web.router.settings.auth_password", "testpass")
    web._test_app.state.emby_client = AsyncMock()
    web._test_app.state.emby_client.authenticate_user.side_effect = UnknownServerError("which one?")
    answer = await web.post(
        "/login", data={"username": "Zoe", "password": password}, headers={"origin": "http://test"},
        follow_redirects=False)
    assert answer.headers["location"] == location
    if location != "/":
        web.cookies.clear()
        assert "EMBY_API_KEY" in (await web.get(location)).text


@pytest.mark.parametrize("order", ["AB", "BA"])
async def test_legacy_user_keeps_unprefixed_ids_in_either_order(db, order):
    await add_user(db, "ann")
    servers = {}
    for name in order:
        servers[name] = await servers_db.recognise(
            db, name, answers("ann" if name == "A" else "zoe"), others=servers_db.OtherServers(frozenset(set(order)))
        )
    assert servers["A"].id_prefix == ""
    assert servers["B"].id_prefix


async def test_two_reinstalled_clones_cannot_claim_each_others_history(db):
    for name in "AB":
        server = await servers_db.recognise(db, name, answers("ann"), others=servers_db.OtherServers(frozenset({"A", "B"})))
        await add_user(db, server.add_prefix("ann"), name)
    with pytest.raises(UnknownServerError, match="multiple"):
        await servers_db.recognise(db, "C", answers("ann"), others=servers_db.OtherServers(frozenset({"C", "D"})))
    assert await servers_db.recognise(db, "A", answers()) == KnownServer(1, "")
    assert await servers_db.recognise(db, "B", answers()) == KnownServer(2, "s2-")


async def test_libraries_that_are_gone_are_forgotten(db):
    await db.executemany(
        "INSERT INTO libraries (emby_library_id, server_id) VALUES (?, ?)",
        [("1", 1), ("2", 1), ("3", None), ("s2-1", 2), ("s2-3", None), ("9", 4)])
    left = "SELECT emby_library_id FROM libraries ORDER BY id"
    await libraries_db.delete_missing_libraries(db, 1, ["1"])
    assert await rows(db, left) == [("1",), ("s2-1",), ("s2-3",), ("9",)]
    await libraries_db.delete_missing_libraries(db, 2, ["s2-4"])
    assert await rows(db, left) == [("1",), ("9",)]


async def test_sync_forgets_a_library(db, further, monkeypatch):
    monkeypatch.setattr(database, "_db", db)
    await db.execute("INSERT INTO libraries (emby_library_id, server_id) VALUES ('s2-6', 2), ('5', 1)")
    poller = SessionPoller(further, ActivityProcessor(SessionStateTracker(), lambda: db), AsyncMock())
    await poller._sync_metadata()
    assert set(await rows(db, "SELECT emby_library_id FROM libraries")) == {("s2-5",), ("5",)}
    monkeypatch.setattr(further, "get_libraries", AsyncMock(return_value=[]))  # still starting
    await poller._sync_metadata()
    assert set(await rows(db, "SELECT emby_library_id FROM libraries")) == {("s2-5",), ("5",)}
