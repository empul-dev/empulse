"""The connection over which open pages are told to refresh."""

import json

import pytest

from empulse.web.auth import SessionUser
from empulse.web.websocket import BrowserWSManager


class Tab:
    """What Starlette passes on of a browser tab."""

    class client:
        host = "10.0.0.1"  # for everyone, as behind a proxy

    def __init__(self):
        self.is_open = False
        self.received = []

    async def accept(self):
        self.is_open = True

    async def close(self, code):
        self.is_open = False

    async def send_text(self, text):
        self.received.append(json.loads(text)["target"])


async def test_everyone_behind_a_proxy_gets_live_updates():
    manager = BrowserWSManager()
    tabs = [Tab() for _ in range(30)]
    for number, tab in enumerate(tabs):
        assert await manager.connect(tab, SessionUser(f"user{number}", "", "admin"))
    await manager.broadcast("now-playing", None)
    assert all(tab.received == ["now-playing"] for tab in tabs)


@pytest.mark.parametrize("user", [SessionUser("ann", "", "admin"), None])
async def test_one_user_cannot_take_all_connections(user):
    manager = BrowserWSManager()
    tabs = [Tab() for _ in range(BrowserWSManager.MAX_PER_USER + 1)]
    accepted = [await manager.connect(tab, user) for tab in tabs]
    assert accepted == [True] * BrowserWSManager.MAX_PER_USER + [False]
    assert await manager.connect(Tab(), SessionUser("ben", "", "admin"))
    manager.disconnect(tabs[0])
    assert await manager.connect(Tab(), user)


async def test_refresh_during_the_handshake_does_not_lose_the_tab():
    manager = BrowserWSManager()

    class SlowTab(Tab):
        async def accept(self):
            await manager.broadcast("now-playing", None)
            await super().accept()

        async def send_text(self, text):
            if not self.is_open:
                raise RuntimeError("not accepted yet")
            await super().send_text(text)

    tab = SlowTab()
    await manager.connect(tab, SessionUser("ann", "", "admin"))
    await manager.broadcast("now-playing", None)
    assert tab.received == ["now-playing"]


async def test_a_failed_handshake_frees_its_place(monkeypatch):
    monkeypatch.setattr(BrowserWSManager, "MAX_PER_USER", 1)
    manager = BrowserWSManager()

    class GoneTab(Tab):
        async def accept(self):
            assert not await manager.connect(Tab(), None)  # it already takes the only place
            raise RuntimeError("gone")

    with pytest.raises(RuntimeError):
        await manager.connect(GoneTab(), None)
    assert await manager.connect(Tab(), None)


def test_a_refused_tab_is_closed_without_an_error(monkeypatch):
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from empulse.app import create_app
    from empulse.config import settings

    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "emby_api_key", "")
    monkeypatch.setattr(BrowserWSManager, "MAX_PER_USER", 0)
    with pytest.raises(WebSocketDisconnect) as refused, TestClient(create_app()).websocket_connect("/ws"):
        pass
    assert refused.value.code == 1013
