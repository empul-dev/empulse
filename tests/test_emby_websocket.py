import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from empulse.emby.server import EmbyServer
from empulse.emby.websocket import EmbyWebSocket

SERVER = EmbyServer("https://emby:8096/", "key")


@pytest.mark.parametrize(
    "message_type",
    [
        "PlaybackStart",
        "PlaybackStopped",
        "PlaybackProgress",
        "SessionEnded",
        "Play",
        "Playstate",
    ],
)
async def test_playback_events_trigger_poll(monkeypatch, message_type):
    connection = AsyncMock()
    connection.__aenter__.return_value.__aiter__.return_value = [
        "invalid JSON",
        json.dumps({"MessageType": "KeepAlive"}),
        json.dumps({"MessageType": message_type}),
    ]
    connect = Mock(return_value=connection)
    monkeypatch.setattr("empulse.emby.websocket.websockets.connect", connect)
    poller = AsyncMock()

    await EmbyWebSocket(poller, SERVER)._connect()

    poller.trigger_poll.assert_awaited_once_with()
    connect.assert_called_once_with(
        "wss://emby:8096/embywebsocket", additional_headers={"X-Emby-Token": "key"}
    )


async def test_connection_failure_retries_and_cancellation_stops_listener(monkeypatch):
    listener = EmbyWebSocket(AsyncMock(), SERVER)
    connect = AsyncMock(side_effect=[OSError("disconnected"), asyncio.CancelledError()])
    sleep = AsyncMock()
    monkeypatch.setattr(listener, "_connect", connect)
    monkeypatch.setattr("empulse.emby.websocket.asyncio.sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        await listener.run()

    assert connect.await_count == 2
    sleep.assert_awaited_once_with(5)
