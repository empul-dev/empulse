"""Emby with fixed latency, a large catalog and a few streams."""

import asyncio
import os

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

LATENCY = 0.02
SERVER = "bench"  # as in make_db.py
IMAGE = b"\xff\xd8\xff" + os.urandom(30_000)
CATALOG = [
    {
        "Id": str(900_000 + i),
        "Name": f"Title {i:05d}",
        "Type": "Movie" if i % 3 else "Series",
        "ProductionYear": 1980 + i % 45,
        "Overview": "Lorem ipsum " * 25,
        "PremiereDate": "2020-01-01T00:00:00Z",
        "DateCreated": "2024-01-01T00:00:00Z",
        "RunTimeTicks": 60_000_000_000 + i,
    }
    for i in range(5000)
]
EPISODES_OF_A_SERIES = 30
USED_BY_A_USER = 2000

STREAMS = [
    {"Type": "Video", "Codec": "hevc", "Width": 3840, "Height": 2160, "BitRate": 20_000_000, "RealFrameRate": 23.976},
    *[{"Type": "Audio", "Codec": "ac3", "Channels": 6, "BitRate": 640_000}] * 6,
    *[{"Type": "Subtitle", "Codec": "srt"}] * 20,
]


def with_file(item: dict) -> dict:
    source = {"Id": item["Id"], "Path": f"/media/{item['Id']}.mkv", "Size": 4_000_000_000, "MediaStreams": STREAMS}
    return item | {"MediaSources": [source]}


EPISODES = [
    {"Id": f"{series['Id']}{n:02d}", "Name": f"Episode {n}", "Type": "Episode", "SeriesId": series["Id"],
     "SeriesName": series["Name"], "DateCreated": series["DateCreated"]}
    for series in CATALOG if series["Type"] == "Series" for n in range(EPISODES_OF_A_SERIES)
]


app = FastAPI()
app.state.streams = 0  # set with /_streams?n=3


def session(i: int) -> dict:
    if i >= app.state.streams:
        return {"Id": f"idle{i}", "UserId": f"u{i}", "UserName": f"u{i}", "DeviceId": f"d{i}", "Client": "Web"}
    return {
        "Id": f"s{i}",
        "UserId": f"{i:032x}",
        "UserName": f"user{i}",
        "Client": "Emby Web",
        "DeviceName": "Chrome",
        "DeviceId": f"d{i}",
        "RemoteEndPoint": "192.168.1.5",
        "NowPlayingItem": {
            "Id": str(900_001 + 3 * i),
            "Name": f"Title {i}",
            "Type": "Movie",
            "ProductionYear": 2024,
            "RunTimeTicks": 72_000_000_000,
            "Container": "mkv",
            "MediaStreams": STREAMS,
        },
        "PlayState": {"PositionTicks": 36_000_000_000, "IsPaused": False, "PlayMethod": "DirectPlay"},
    }


def items(query) -> dict:
    if query.get("Ids"):
        wanted = set(query["Ids"].split(","))
        return {"Items": [item for item in CATALOG if item["Id"] in wanted]}
    types = (query.get("IncludeItemTypes") or "Movie,Series").split(",")
    search = query.get("SearchTerm", "").lower()
    found = [item for item in CATALOG + EPISODES if item["Type"] in types and search in item["Name"].lower()]
    if "UserData" in query.get("Fields", ""):  # of a user, by date or with a filter
        found = found[::len(found) // USED_BY_A_USER] if query.get("Filters") != "IsResumable" else []
        found = [item | {"UserData": {"Played": True, "LastPlayedDate": "2023-01-01T00:00:00Z"}} for item in found]
    start = int(query.get("StartIndex", 0))
    page = found[start : start + int(query.get("Limit", 100))]
    if "MediaSources" in query.get("Fields", ""):
        page = [with_file(item) for item in page]
    return {"Items": page, "TotalRecordCount": len(found)}


@app.get("/_streams")
async def set_streams(n: int) -> int:
    app.state.streams = n
    return n


@app.websocket("/embywebsocket")
async def websocket(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        pass


@app.get("/{path:path}")
async def answer(path: str, request: Request) -> Response:
    await asyncio.sleep(LATENCY)
    if "Images" in path:
        return Response(status_code=404) if path.startswith("Users") else Response(IMAGE, media_type="image/jpeg")
    if path == "Sessions":
        return JSONResponse([session(i) for i in range(12)])
    if path == "Users":
        return JSONResponse(
            [{"Id": f"{i:032x}", "Name": f"user{i}", "Policy": {"IsAdministrator": i == 0}} for i in range(40)]
        )
    if path in ("System/Info", "System/Info/Public"):
        return JSONResponse({"ServerName": "Fake", "Version": "4.9", "Id": SERVER})
    if path == "Library/VirtualFolders":
        return JSONResponse([])
    if path.endswith("Items"):
        return JSONResponse(items(request.query_params))
    return Response(status_code=404)
