"""Servers that are down, refused, taken out of the config and added again, on a running Empulse."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock

import httpx
import pytest

from empulse.backups import backup_root
from empulse.database import close_db, get_db, init_db
from empulse.db import users as users_db
from empulse.safe_write import ChangeError
from empulse.web.auth import COOKIE_NAME
from tests.test_removed_users import add_login
from tests.test_servers import add_user, rows


class Cinema:
    """A fake Emby. All of them use the same IDs for their items and libraries."""

    def __init__(self, name, *users):
        self.id = self.name = name
        self.users = list(users)
        self.is_down = False
        self.is_playing = True

    def answer(self, request):
        if self.is_down:
            raise httpx.ConnectError("down")
        path = request.url.path
        item = {"Id": "42", "Name": f"Film {self.name}", "Type": "Movie", "RunTimeTicks": 60_000_000_000}
        if "/Images/" in path:
            return httpx.Response(200, content=self.name.encode(), headers={"Content-Type": "image/jpeg"})
        info = {"Id": self.id, "ServerName": f"Cinema {self.name}", "Version": "4.9", "LocalAddress": f"http://{self.name}"}
        session = {"Id": "s", "UserId": self.users[0], "UserName": self.name, "DeviceId": "d", "NowPlayingItem": item}
        return httpx.Response(200, json={
            "/System/Info/Public": info,
            "/System/Info": info,
            "/Users": [{"Id": user, "Name": user.title(), "ServerId": self.id} for user in self.users],
            "/Library/VirtualFolders": [{"Id": "3", "Name": f"Movies {self.name}", "CollectionType": "movies"}],
            "/Items": {"Items": [item], "TotalRecordCount": 1},
            "/Sessions": [session] if self.is_playing else [],
        }[path])


@pytest.fixture
def cinemas(monkeypatch, tmp_path):
    from empulse.config import settings

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "empulse.db"))
    monkeypatch.setattr(settings, "emby_api_key", "key")
    monkeypatch.setattr(settings, "auth_password", "admin")
    monkeypatch.setattr(settings, "disable_update_check", True)
    monkeypatch.setattr(settings, "poll_interval", 0.02)
    monkeypatch.setattr("websockets.connect", Mock(side_effect=ConnectionRefusedError))
    return {name: Cinema(name, user) for name, user in (("North", "ann"), ("South", "ben"), ("West", "cat"))}


@pytest.fixture
def start(cinemas, monkeypatch):
    """Empulse with these servers in its config, and a browser in which an admin is logged in."""
    @asynccontextmanager
    async def start(*names):
        from empulse.app import create_app, lifespan

        for number in (2, 3):
            monkeypatch.delenv(f"EMBY_URL_{number}", raising=False)
            monkeypatch.delenv(f"EMBY_API_KEY_{number}", raising=False)
        for number, _ in list(enumerate(names, 1))[1:]:
            monkeypatch.setenv(f"EMBY_URL_{number}", f"http://localhost:{8095 + number}")
            monkeypatch.setenv(f"EMBY_API_KEY_{number}", "key")

        async def answer(self, request):
            return cinemas[names[request.url.port - 8096]].answer(request)

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
        app = create_app()
        async with lifespan(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Origin": "http://test"}
        ) as browser:
            await browser.post("/login", data={"password": "admin"})
            browser.app = app
            yield browser

    return start


async def until(condition):
    async with asyncio.timeout(3):
        while not await condition():
            await asyncio.sleep(0.01)


def synced(*user_ids):
    """These users are stored, and what their servers say about themselves, which comes after the users."""
    async def condition():
        found = await rows(get_db(), """SELECT emby_user_id FROM users LEFT JOIN servers ON emby_id = server_id
            WHERE presence = 'present' AND (emby_id IS NULL OR name IS NOT NULL)""")
        return {(user_id,) for user_id in user_ids} <= set(found)
    return until(condition)


def streaming(browser, *titles):
    async def condition():
        page = (await browser.get("/api/now-playing")).text
        return all(title in page for title in titles)
    return until(condition)


async def presence():
    return dict(await rows(get_db(), "SELECT emby_user_id, presence FROM users"))


async def test_starts_without_an_unreachable_server_and_picks_it_up(cinemas, start):
    cinemas["South"].is_down = True
    async with start("North", "South") as browser:
        await streaming(browser, "Film North")
        await synced("ann")
        settings = (await browser.get("/settings")).text
        assert "http://localhost:8097" in settings and "Emby could not be reached." in settings
        for page in ("/", "/history", "/libraries", "/users", "/api/recently-added", "/api/history-table"):
            assert (await browser.get(page)).status_code == 200
        assert "Film North" in (await browser.get("/api/recently-added")).text

        cinemas["South"].is_down = False
        await streaming(browser, "Film North", "Film South")
        await synced("ann", "s2-ben")  # without waiting for the next hourly sync
        settings = (await browser.get("/settings")).text
        assert "Cinema South" in settings and "Unreachable" not in settings


async def test_starts_without_the_first_server(cinemas, start):
    async with start("North", "South"):
        await synced("ann", "s2-ben")
    cinemas["North"].is_down = True
    async with start("North", "South") as browser:
        await streaming(browser, "Film South")
        assert "Not identified yet" in (await browser.get("/settings")).text
        assert (await presence())["ann"] == "present"  # unreachable is not disconnected
        cinemas["North"].is_down = False
        await streaming(browser, "Film North", "Film South")
    assert (await rows_after("SELECT DISTINCT user_id, item_id FROM history ORDER BY 1")) == [
        ("ann", "42"), ("s2-ben", "s2-42")]


async def rows_after(sql):
    """Read the database of an Empulse that was stopped."""
    await init_db()
    try:
        return await rows(get_db(), sql)
    finally:
        await close_db()


async def test_outage_leaves_the_other_server_alone(cinemas, start):
    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        cinemas["South"].is_down = True

        async def is_noticed():
            return "Unreachable" in (await browser.get("/settings")).text
        await until(is_noticed)
        assert "Cinema South" in (await browser.get("/settings")).text
        recent = (await browser.get("/api/recently-added?limit=5")).text
        assert "Film North" in recent and "Film South" not in recent
        unwatched = (await browser.get("/api/unwatched?library_id=s2-3")).json()
        assert unwatched["error"]  # and not "everything was watched"


async def test_second_server_with_the_same_id_is_refused(cinemas, start):
    cinemas["South"].id = "North"
    async with start("North", "South", "West") as browser:
        await streaming(browser, "Film North", "Film West")
        settings = (await browser.get("/settings")).text
        assert "Refused" in settings
        assert "It has the same Emby server ID as Cinema North (http://localhost:8096)." in settings
        assert "Film South" not in (await browser.get("/api/now-playing")).text
        assert await rows(get_db(), "SELECT emby_id, id_prefix FROM servers") == [("North", ""), ("West", "s2-")]


async def test_connection_test_of_each_server(cinemas, start):
    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        cinemas["South"].is_down = True
        south = (await browser.post("/api/servers/1/test")).text
        assert "Unreachable" in south and "Answered" not in south
        north = (await browser.post("/api/servers/0/test")).text
        assert "Answered" in north
        assert (await browser.post("/api/servers/2/test")).status_code == 404


@pytest.mark.parametrize("remaining", [["North"], ["North", "West"]])
async def test_disconnected_server_keeps_its_plays_and_finds_them_again(cinemas, start, remaining):
    cinemas["South"].users.append("dan")
    names = ["North", "South", *remaining[1:]]
    async with start(*names) as browser:
        await streaming(browser, "Film North", "Film South")
        await synced("ann", "s2-ben", "s2-dan")
        cinemas["South"].users.remove("dan")
        await users_db.mark_and_log_out_removed_users(
            get_db(), await browser.app.state.connections.clients[1].get_users(), pinned_server="South")
        assert (await presence())["s2-dan"] == "removed"

    async with start(*remaining) as browser:
        await synced("ann")

        async def is_marked():
            found = await presence()
            return found["s2-ben"] == found["s2-dan"] == "other_server"
        await until(is_marked)
        settings = (await browser.get("/settings")).text
        assert "No longer connected" in settings and "Cinema South" in settings
        assert "delete-user" not in (await browser.get("/users")).text.partition("<script")[0]
        for user in ("s2-ben", "s2-dan"):
            with pytest.raises(ChangeError):
                await browser.app.state.removed_users.delete(user)
        history = (await browser.get("/api/history-table")).text
        assert "Film South" in history and "Cinema South" in history

    async with start(*names) as browser:
        await synced("ann", "s2-ben")
        assert "No longer connected" not in (await browser.get("/settings")).text

        async def is_removed():
            return (await presence())["s2-dan"] == "removed"
        await until(is_removed)
        assert await rows(get_db(), "SELECT DISTINCT user_id FROM history WHERE item_name = 'Film South'") == [("s2-ben",)]


async def test_server_from_before_the_update_gets_its_old_plays_back(cinemas, start, tmp_path):
    await init_db()
    db = get_db()
    for user, server in (("ann", "North"), ("ben", "South")):
        await add_user(db, user, server)
        await db.execute(
            "INSERT INTO history (session_key, user_id, item_id, item_name, item_type, started_at, stopped_at,"
            " duration_seconds) VALUES ('s', ?, '42', ?, 'Movie', '2024-01-01', '2024-01-01', 3600)", [user, server])
    await db.commit()
    await close_db()

    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        await streaming(browser, "Film North", "Film South")
        assert await rows(get_db(), "SELECT emby_user_id FROM users ORDER BY id") == [("ann",), ("s2-ben",)]
        assert await rows(get_db(), "SELECT user_id, item_id FROM history WHERE started_at < '2025' ORDER BY id") == [
            ("ann", "42"), ("s2-ben", "s2-42")]
        assert "South" in (await browser.get("/users/s2-ben")).text
    root = backup_root((tmp_path / "empulse.db").resolve())
    assert len(list(root.glob("server-*"))) == 1


async def test_normal_users_cannot_test_connections(cinemas, start):
    async with start("North") as browser:
        await synced("ann")
        browser.cookies.set(COOKIE_NAME, await add_login(get_db(), "ann"))
        assert (await browser.post("/api/servers/0/test")).status_code in (302, 403)


async def add_users_from_before_servers_were_stored():
    await init_db()
    for user in ("ann", "ben"):
        await add_user(get_db(), user)
        await get_db().execute(
            "INSERT INTO history (session_key, user_id, item_id, item_type, started_at, stopped_at)"
            " VALUES ('s', ?, '7', 'Movie', '2024-01-01', '2024-01-01')", [user])
    await get_db().commit()
    await close_db()


OLD_PLAYS = "SELECT user_id, item_id, server_id FROM history WHERE started_at < '2025' ORDER BY id"


async def test_users_without_a_server_wait_for_the_one_that_is_down(cinemas, start):
    await add_users_from_before_servers_were_stored()
    cinemas["South"].is_down = True
    async with start("North", "South") as browser:
        await synced("ann")
        await streaming(browser, "Film North")
        assert (await presence())["ben"] == "present"
        with pytest.raises(ChangeError):
            await browser.app.state.removed_users.delete("ben")
        cinemas["South"].is_down = False
        await synced("ann", "s2-ben")
        assert set(await presence()) == {"ann", "s2-ben"}
        assert await rows(get_db(), OLD_PLAYS) == [("ann", "7", 1), ("s2-ben", "s2-7", 2)]


async def test_users_who_were_taken_for_removed_ones_return_with_their_server(cinemas, start):
    """While only one server is connected, nothing shows that they are from another one."""
    await add_users_from_before_servers_were_stored()
    async with start("North"):
        async def is_removed():
            return (await presence())["ben"] == "removed"
        await until(is_removed)
    async with start("North", "South"):
        await synced("ann", "s2-ben")
        assert set(await presence()) == {"ann", "s2-ben"}
        assert await rows(get_db(), OLD_PLAYS) == [("ann", "7", 1), ("s2-ben", "s2-7", 2)]


async def test_user_removed_from_the_original_stays_there_when_a_copy_is_added(cinemas, start):
    cinemas["North"].users.append("ben")
    async with start("North"):
        await synced("ann", "ben")
        cinemas["North"].users.remove("ben")
    cinemas["South"].users = ["ann", "ben"]
    async with start("North", "South"):
        await synced("ann", "s2-ann", "s2-ben")

        async def is_removed():
            return (await presence())["ben"] == "removed"
        await until(is_removed)


async def test_single_server_replaced_while_running_keeps_the_ids_of_both(cinemas, start, tmp_path):
    await init_db()
    for user, server in (("ann", "North"), ("ben", "South")):
        await add_user(get_db(), user, server)
    await close_db()
    async with start("North") as browser:
        await synced("ann")
        await streaming(browser, "Film North")
        north = cinemas["North"]
        north.is_down = True

        async def is_noticed():
            return "Unreachable" in (await browser.get("/settings")).text
        await until(is_noticed)
        north.id, north.name, north.users, north.is_down = "South", "South", ["ben"], False
        await streaming(browser, "Film South")
        assert set(await presence()) == {"ann", "ben"}
    assert not list(backup_root((tmp_path / "empulse.db").resolve()).glob("server-*"))


async def test_the_earlier_address_wins_when_it_returns(cinemas, start):
    cinemas["South"].id = "North"
    async with start("North"):
        await synced("ann")
    cinemas["North"].is_down = True
    async with start("North", "South") as browser:
        await streaming(browser, "Film South")
        cinemas["North"].is_down = False
        await streaming(browser, "Film North")

        async def only_the_first():
            return "Film South" not in (await browser.get("/api/now-playing")).text
        await until(only_the_first)
        assert "It has the same Emby server ID as Cinema North (http://localhost:8096)." in (
            await browser.get("/settings")).text


async def test_connection_test_does_not_delay_the_users_of_a_server_that_is_back(cinemas, start, monkeypatch):
    from empulse.config import settings
    monkeypatch.setattr(settings, "poll_interval", 0.3)
    cinemas["South"].is_down = True
    async with start("North", "South") as browser:
        await streaming(browser, "Film North")
        cinemas["South"].is_down = False
        await browser.post("/api/servers/1/test")
        await synced("s2-ben")


async def test_single_server_that_is_down_is_listed_once(cinemas, start):
    async with start("North"):
        await synced("ann")

        async def is_stored():
            return await rows(get_db(), "SELECT name FROM servers") == [("Cinema North",)]
        await until(is_stored)
    cinemas["North"].is_down = True
    async with start("North") as browser:
        page = (await browser.post("/api/servers/0/test")).text
        assert "Cinema North" in page and "4.9" in page and "Unreachable" in page
        assert page.count("<tr>") == 2  # with the header


async def test_failed_takeover_is_not_tried_with_every_poll(cinemas, start, monkeypatch):
    await add_users_from_before_servers_were_stored()
    tried = []

    def full_disk(*args):
        tried.append(args)
        raise OSError("full")

    monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
    async with start("North", "South") as browser:
        await streaming(browser, "Film North")
        await asyncio.sleep(0.3)  # several polls
        assert len(tried) == 1
        assert "could not be taken over" in (await browser.get("/settings")).text
        assert "Film South" not in (await browser.get("/api/now-playing")).text


async def gone(user_id):
    async def is_removed():
        return (await presence()).get(user_id) == "removed"
    await until(is_removed)


async def test_removed_user_of_a_disconnected_server_is_no_evidence(cinemas, start):
    """South has a user who was only taken for a removed one of North, which does not make it North."""
    await add_users_from_before_servers_were_stored()
    async with start("North"):
        await gone("ben")
        await synced("ann")
    async with start("West"):
        await synced("s2-cat")
    async with start("West", "South") as browser:
        await synced("s2-cat", "ben")
        assert (await presence())["ann"] == "other_server"
        with pytest.raises(ChangeError):
            await browser.app.state.removed_users.delete("ann")
        settings = (await browser.get("/settings")).text
        assert "Cinema North" in settings and "Cinema South" in settings
    async with start("North", "West", "South"):
        await synced("ann", "s2-cat", "s3-ben")
        assert set(await presence()) == {"ann", "s2-cat", "s3-ben"}
        assert await rows(get_db(), OLD_PLAYS) == [("ann", "7", 1), ("s3-ben", "s3-7", 3)]


async def test_copy_cannot_tell_who_was_removed_while_the_original_is_down(cinemas, start):
    cinemas["North"].users = ["ann", "eve"]
    async with start("North"):
        await synced("ann", "eve")
    cinemas["South"].id, cinemas["South"].users = "North", ["ann"]
    cinemas["North"].is_down = True
    async with start("North", "South") as browser:
        await streaming(browser, "Film South")
        await browser.app.state.poller._sync_metadata()
        with pytest.raises(ChangeError):
            await browser.app.state.removed_users.delete("eve")
        assert (await presence())["eve"] == "present"
        cinemas["North"].users = ["ann"]
        cinemas["North"].is_down = False
        await gone("eve")  # now the original says so


@pytest.mark.parametrize("stray_server", [None, "North"])
async def test_known_server_gets_all_of_its_earlier_users_back(cinemas, start, stray_server):
    cinemas["South"].users = ["ben", "dan"]
    await add_users_from_before_servers_were_stored()
    await init_db()
    await add_user(get_db(), "dan", stray_server)
    await get_db().execute("UPDATE users SET server_id = 'North' WHERE emby_user_id = 'ann'")
    await get_db().execute("UPDATE users SET server_id = 'South' WHERE emby_user_id = 'ben'")
    if stray_server:
        await get_db().execute("UPDATE users SET presence = 'removed' WHERE emby_user_id = 'dan'")
    await get_db().execute(
        "INSERT INTO history (session_key, user_id, item_id, item_type, started_at, stopped_at)"
        " VALUES ('s', 'dan', '7', 'Movie', '2024-01-01', '2024-01-01')")
    await get_db().commit()
    await close_db()
    async with start("North", "South"):
        await synced("ann", "s2-ben", "s2-dan")
        assert set(await presence()) == {"ann", "s2-ben", "s2-dan"}
        assert await rows(get_db(), OLD_PLAYS) == [
            ("ann", "7", 1), ("s2-ben", "s2-7", 2), ("s2-dan", "s2-7", 2)]


@pytest.mark.parametrize("is_stored", [True, False])
async def test_single_server_keeps_its_ids_beside_a_disconnected_one(cinemas, start, tmp_path, is_stored):
    """Nothing is rewritten until both are in the config, so that an earlier release still works."""
    await add_users_from_before_servers_were_stored()
    if is_stored:
        await init_db()
        await get_db().execute("UPDATE users SET server_id = 'North' WHERE emby_user_id = 'ann'")
        await get_db().commit()
        await close_db()
    else:
        async with start("North"):  # Ben is taken for a removed user of it
            await gone("ben")
    async with start("South"):
        await synced("ben")

        async def is_assigned():
            return await rows(get_db(), OLD_PLAYS) == [("ann", "7", 1), ("ben", "7", 2)]
        await until(is_assigned)
        assert await presence() == {"ann": "other_server", "ben": "present"}
    root = backup_root((tmp_path / "empulse.db").resolve())
    assert not list(root.glob("server-*"))
    async with start("North", "South"):
        await synced("ann", "s2-ben")
        assert await rows(get_db(), OLD_PLAYS) == [("ann", "7", 1), ("s2-ben", "s2-7", 2)]
    assert len(list(root.glob("server-*"))) == 1


async def test_user_on_none_of_the_servers_is_removed_once_all_have_answered(cinemas, start):
    await add_users_from_before_servers_were_stored()
    await init_db()
    await add_user(get_db(), "ghost")
    await close_db()
    cinemas["South"].is_down = True
    async with start("North", "South") as browser:
        await synced("ann")
        await browser.app.state.poller._sync_metadata()
        assert (await presence())["ghost"] == "present"
        cinemas["South"].is_down = False
        await gone("ghost")
        assert await presence() == {"ann": "present", "s2-ben": "present", "ghost": "removed"}
        await browser.app.state.removed_users.delete("ghost")
        assert "ghost" not in await presence()


async def test_user_without_a_server_can_be_from_a_disconnected_one(cinemas, start):
    async with start("North", "West"):
        await synced("ann", "s2-cat")
    await init_db()
    await add_user(get_db(), "ghost")
    await close_db()
    async with start("South", "West") as browser:
        await synced("s3-ben", "s2-cat")
        for client in browser.app.state.connections.clients:
            assert client.server_id
        await browser.app.state.poller._sync_metadata()
        assert (await presence())["ghost"] == "present"
        with pytest.raises(ChangeError, match="not known"):
            await browser.app.state.removed_users.delete("ghost")


async def test_outage_during_the_search_for_users_on_no_server_leaves_the_sync_alone(cinemas, start, monkeypatch):
    await add_users_from_before_servers_were_stored()
    await init_db()
    await add_user(get_db(), "ghost")
    await close_db()
    cinemas["South"].is_down = True
    async with start("North", "South") as browser:
        await synced("ann")
        connections = browser.app.state.connections
        monkeypatch.setattr("empulse.config.settings.poll_interval", 60)
        await asyncio.sleep(0.1)  # no poll finds South in the moment in which it answers
        cinemas["South"].is_down = False
        await connections.test(1)
        cinemas["South"].is_down = True
        poller = browser.app.state.poller
        await poller._sync_metadata()
        assert poller._is_metadata_synced
        assert (await presence())["ghost"] == "present"


@pytest.mark.parametrize("names", [["North"], ["North", "South"]])
async def test_settings_show_the_poll_interval_once(cinemas, start, names):
    async with start(*names) as browser:
        await synced("ann")

        async def is_shown():
            return (await browser.get("/settings")).text.lower().count("poll interval") == 1
        await until(is_shown)
