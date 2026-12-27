import asyncio
from unittest.mock import Mock

import httpx
import pytest

from empulse.config import Settings
from empulse.emby.client import EmbyClient
from empulse.emby.server import EmbyServer


@pytest.mark.parametrize("missing", ["URL", "API_KEY"])
def test_numbered_servers_require_pairs(monkeypatch, missing):
    monkeypatch.setenv("EMBY_URL_37", "http://localhost:8370")
    monkeypatch.setenv("EMBY_API_KEY_37", "key")
    config = Settings(emby_api_key="first")
    assert config.servers == [EmbyServer(config.emby_url, "first"), EmbyServer("http://localhost:8370", "key")]
    monkeypatch.delenv(f"EMBY_{missing}_37")
    with pytest.raises(ValueError, match=f"EMBY_{missing}_37"):
        config.servers


def test_settings_left_empty_are_no_server(monkeypatch):
    monkeypatch.setenv("EMBY_URL_2", "")
    monkeypatch.setenv("EMBY_API_KEY_2", " ")
    assert len(Settings(emby_api_key="").servers) == 1


def test_links_lead_to_the_external_address(monkeypatch):
    monkeypatch.setenv("EMBY_URL_2", "http://south:8096")
    monkeypatch.setenv("EMBY_API_KEY_2", "key")
    monkeypatch.setenv("EMBY_EXTERNAL_URL_2", " https://example.com/emby/ ")
    north, south = Settings(emby_url="http://emby:8096/", emby_api_key="first", emby_external_url="").servers
    assert (north.base_url, north.link_url) == ("http://emby:8096", "http://emby:8096")
    assert (south.base_url, south.link_url) == ("http://south:8096", "https://example.com/emby")
    assert EmbyClient(south).web_link("8").startswith("https://example.com/emby/web/index.html#!/item?id=8&")


@pytest.mark.parametrize("url", ["emby.example.com", "javascript:alert(1)", "https://"])
def test_an_external_address_is_a_web_address(monkeypatch, url):
    with pytest.raises(ValueError, match="EMBY_EXTERNAL_URL must begin with"):
        Settings(emby_external_url=url).servers


@pytest.fixture
async def two_servers(monkeypatch, sample_emby_session_data, request, tmp_path):
    from empulse.app import create_app, lifespan
    from empulse.config import settings

    monkeypatch.setattr(settings, "emby_api_key", "first")
    monkeypatch.setattr(settings, "auth_password", "admin")
    monkeypatch.setattr(settings, "disable_update_check", True)
    monkeypatch.setattr(settings, "poll_interval", 0.05)
    monkeypatch.setenv("EMBY_URL_2", "http://localhost:8097")
    monkeypatch.setenv("EMBY_API_KEY_2", "second")
    streams = {"North": True, "South": True}
    stopped = []

    async def answer(self, request):
        name = "North" if request.url.port == 8096 else "South"
        path = request.url.path
        item = sample_emby_session_data["NowPlayingItem"] | {"Id": "42", "Name": f"Film {name}"}
        if path == "/Sessions":
            if streams[name] is None:
                return httpx.Response(503)
            data = [sample_emby_session_data | {"NowPlayingItem": item}] if streams[name] else []
        elif path == "/Sessions/sess123/Playing/Stop":
            stopped.append(name)
            return httpx.Response(204)
        elif path == "/Users":
            data = [{"Id": "user1", "Name": name, "ServerId": name}]
        elif path == "/Library/VirtualFolders":
            data = [{"Id": "3", "Name": name, "CollectionType": "movies"}]
        elif path == "/Items":
            if request.url.params.get("SortBy") == "SortName":
                item = item | {"Id": "43", "Name": "Film North", "ProductionYear": 1984}
            data = {"Items": [item], "TotalRecordCount": 1}
        elif path in ("/Items/42/Images/Primary", "/Users/user1/Images/Primary"):
            return httpx.Response(200, content=name.encode(), headers={"Content-Type": "image/jpeg"})
        else:
            identity = "Replacement" if streams[name] is None else name
            data = {"Id": identity, "ServerName": f"Cinema {name}"}
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
    monkeypatch.setattr("websockets.connect", Mock(side_effect=ConnectionRefusedError))
    previous = getattr(request, "param", "")
    if previous:
        from empulse.database import init_db, get_db, close_db
        from empulse.db import users

        monkeypatch.setattr(settings, "db_path", str(tmp_path / "history.db"))
        await init_db()
        try:
            await users.upsert_user(get_db(), {"is_first_server": True,
                "emby_user_id": "user1", "username": "North", "server_id": previous,
                "is_admin": 0, "thumb_url": None, "last_seen": None,
            })
        finally:
            await close_db()
    app = create_app()
    async with lifespan(app):
        async with asyncio.timeout(2):
            while len(app.state.state_tracker.get_all_sessions()) < 2:
                await asyncio.sleep(0.01)
        yield app, streams, stopped, previous


async def test_independent_streams_and_history(two_servers):
    from empulse.database import get_db
    from empulse.db import history, libraries, users
    from empulse.play_scope import EVERYONE

    app, streams, _, _ = two_servers
    db = get_db()
    assert {lib["emby_library_id"] for lib in await libraries.get_all_libraries(db, EVERYONE)} == {"3", "s2-3"}
    for user in ("user1", "s2-user1"):
        assert (await users.get_user(db, user))["presence"] == "present"
    streams.update(North=False, South=None)
    async with asyncio.timeout(2):
        while len(app.state.state_tracker.get_all_sessions()) > 1:
            await asyncio.sleep(0.01)
    assert app.state.state_tracker.get_all_sessions()[0]["item_id"] == "s2-42"
    rows = await history.get_history(db, EVERYONE)
    assert {(r["item_id"], r["server_id"]) for r in rows} == {("42", 1), ("s2-42", 2)}


@pytest.fixture
async def browser(two_servers):
    app, _, _, _ = two_servers
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Origin": "http://test"}
    ) as browser:
        await browser.post("/login", data={"password": "admin"})
        yield browser


async def test_stop_refuses_replacement_at_same_address(two_servers, browser):
    _, streams, stopped, _ = two_servers
    streams["South"] = None
    response = await browser.post("/api/sessions/s2-user1_dev1_s2-42/stop")
    assert response.status_code == 502
    assert stopped == []


async def test_pages_images_and_stop_reach_the_owner(two_servers, browser):
    _, _, stopped, _ = two_servers
    for path in ("/api/now-playing", "/api/history-table"):
        response = await browser.get(path)
        assert response.status_code == 200
        assert "Film South" in response.text and "Film North" in response.text
        assert "Cinema South" in response.text and "Cinema North" in response.text
    for prefix, name in (("s2-", "South"), ("", "North")):
        assert (await browser.get(f"/api/img/{prefix}42?w=300")).content == name.encode()
        assert (await browser.get(f"/api/img/user/{prefix}user1")).content == name.encode()
        assert f"Film {name}" in (await browser.get(f"/item/{prefix}42")).text
    response = await browser.post("/api/sessions/s2-user1_dev1_s2-42/stop")
    assert response.status_code == 200
    assert stopped == ["South"]


async def test_catalogs_include_both_servers_and_respect_library(browser):
    recent = (await browser.get("/api/recently-added")).text
    assert "/item/s2-42" in recent and "/item/42" in recent
    catalog = (await browser.get("/api/unwatched?library_id=s2-3")).json()
    assert [item["item_id"] for item in catalog["items"]] == ["s2-43"]


@pytest.mark.parametrize("two_servers", ["Earlier", "South"], indirect=True)
async def test_known_server_keeps_its_users_after_reinstall_or_config_reordering(two_servers):
    app, _, _, previous = two_servers
    users = {s["item_name"]: s["user_id"] for s in app.state.state_tracker.get_all_sessions()}
    assert set(users.values()) == {"user1", "s2-user1"}
    assert users[f"Film {previous if previous == 'South' else 'North'}"] == "user1"
