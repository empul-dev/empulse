"""Emby with the invented library and three streams."""

import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from titles import TITLES, UNPLAYED

POSTER_DIR = Path(os.environ["DEMO_POSTERS"])
POSTERS = {item_id: POSTER_DIR / f"{item_id}.jpg" for item_id in TITLES}
USERS = ["Mia", "Jonas", "Priya", "Tom", "Elena", "Noah", "Sofia", "Leo"]
LIMITS = {"Priya": 5_000_000}  # of plays from outside
SERVER = "demo-server"
OVERVIEW = (
    "The crew of a repair ship is the last to leave a station above Saturn. Then someone on board answers a call "
    "that nobody else can hear, and the way home gets longer with every episode."
)
MINUTE = 60 * 10_000_000

app = FastAPI()


def added(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


CATALOG = [
    {"Id": key, "Name": name, "Type": kind, "ProductionYear": year, "RunTimeTicks": minutes * MINUTE,
     "DateCreated": added(1 + i * 1.7), "PremiereDate": f"{year}-03-14T00:00:00Z", "CommunityRating": 6.8 + i % 5 * 0.4,
     "Overview": OVERVIEW if name == "Last Orbit" else ""}
    for i, (key, (name, kind, year, minutes, _)) in enumerate(reversed(TITLES.items()))
] + [
    {"Id": str(300 + i), "Name": name, "Type": kind, "ProductionYear": year, "Overview": overview,
     "DateCreated": added(380 + i * 83), "PremiereDate": f"{year}-{1 + i * 5 % 12:02d}-{3 + i:02d}T00:00:00Z"}
    for i, (name, kind, year, overview) in enumerate(UNPLAYED)
]
for i, item in enumerate(CATALOG):
    if item["Type"] == "Movie":
        item["Path"] = f"/movies/{item['Id']}.mkv"
        item["Size"] = (6 + i * 17 % 53) * 10**9
EPISODES = [  # one file per series is enough for its size
    {"Id": f"9{item['Id']}", "Name": "Episode 1", "Type": "Episode", "SeriesId": item["Id"], "SeriesName": item["Name"],
     "DateCreated": item["DateCreated"], "Path": f"/series/{item['Id']}.mkv", "Size": (35 + i * 29 % 140) * 10**9}
    for i, item in enumerate(CATALOG) if item["Type"] == "Series"
]
# Played before Empulse was installed
USED = [
    {**item, "UserData": {"Played": True, "LastPlayedDate": added(420 + i * 57)}}
    for i, item in enumerate(item for item in CATALOG if item["Id"] in ("302", "308", "313"))
]


def stream(user: int, key: str, client: str, device: str, ip: str, position: int, transcode: dict | None = None, **item) -> dict:
    name, kind, year, minutes, _ = TITLES[key]
    video = {"Type": "Video", "Codec": "hevc", "Width": 3840, "Height": 2160, "BitRate": 18_000_000, "RealFrameRate": 24}
    playing = {"Id": key, "Name": name, "Type": kind, "ProductionYear": year, "RunTimeTicks": minutes * MINUTE,
               "Container": "mkv", "MediaStreams": [video, {"Type": "Audio", "Codec": "eac3", "Channels": 6}], **item}
    return {
        "Id": f"s{user}", "UserId": f"u{user}", "UserName": USERS[user], "Client": client, "DeviceName": device,
        "DeviceId": f"d{user}", "RemoteEndPoint": ip, "NowPlayingItem": playing,
        "PlayState": {"PositionTicks": position * MINUTE, "PlayMethod": "Transcode" if transcode else "DirectPlay"},
        "TranscodingInfo": transcode,
    }


SESSIONS = [
    stream(0, "103", "Emby for LG", "Living room", "192.168.1.20", 21, Id="1030", Name="Signal Lost", Type="Episode",
           SeriesName="Last Orbit", SeriesId="103", ParentIndexNumber=2, IndexNumber=4),
    stream(3, "201", "Emby for iOS", "iPad", "100.101.12.7", 74, transcode={
        "VideoCodec": "h264", "AudioCodec": "aac", "Container": "ts", "Bitrate": 8_000_000, "Width": 1920, "Height": 1080, "AudioChannels": 2,
        "IsVideoDirect": False, "IsAudioDirect": False, "TranscodeReasons": ["ContainerBitrateExceedsLimit"]}),
    stream(4, "206", "Emby for Android TV", "Bedroom", "192.168.1.34", 38),
]


def plugin_rows() -> list[list[str]]:
    """What the plugin Playback Reporting recorded in the four months before the first play of seed.py."""
    draw = random.Random(3)
    rows = []
    for day in range(486, 366, -1):
        for _ in range(draw.randint(3, 11)):
            user = draw.randrange(len(USERS))
            key = draw.choice([key for key, title in TITLES.items() if title[1] == "Movie"])
            name, kind, _, minutes, _ = TITLES[key]
            started = datetime.now(timezone.utc).replace(hour=draw.randint(17, 21), minute=draw.randrange(60)) - timedelta(days=day)
            time = started.strftime("%Y-%m-%d %H:%M:%S")
            client, device = draw.choice([("Emby for LG", "Living room"), ("Emby for iOS", "iPhone"), ("Emby Web", "Chrome")])
            rows.append([str(len(rows) + 1), time, time, f"u{user}", key, kind, name, "DirectPlay", client, device,
                         str(minutes * 60 * draw.randint(85, 99) // 100), "0", "192.168.1.20", ""])
    return rows


PLUGIN_ROWS = plugin_rows()
PLUGIN_COLUMNS = ["row_id", "started_at", "DateCreated", "UserId", "ItemId", "ItemType", "ItemName", "PlaybackMethod", "ClientName",
                  "DeviceName", "PlayDuration", "PauseDuration", "RemoteAddress", "TranscodeReasons"]


@app.post("/user_usage_stats/submit_custom_query")
async def query_plugin() -> dict:
    return {"colums": PLUGIN_COLUMNS, "results": PLUGIN_ROWS, "message": ""}


@app.post("/Users/AuthenticateByName")
async def sign_in(request: Request) -> Response:
    """With any password."""
    name = (await request.json())["Username"]
    if name not in USERS:
        return Response(status_code=401)
    i = USERS.index(name)
    return JSONResponse({"User": {"Id": f"u{i}", "Name": name, "Policy": {"IsAdministrator": i == 0}}, "ServerId": SERVER})


@app.get("/{path:path}")
async def answer(path: str, request: Request) -> Response:
    query = request.query_params
    if path.startswith("Items/") and "Images/Primary" in path:
        poster = POSTERS.get(path.split("/")[1])
        if poster is None or not poster.is_file():
            return Response(status_code=404)
        return FileResponse(poster)
    if path == "Sessions":
        return JSONResponse(SESSIONS)
    if path == "Users":
        return JSONResponse([{"Id": f"u{i}", "Name": name, "ServerId": SERVER,
                              "Policy": {"IsAdministrator": i == 0, "RemoteClientBitrateLimit": LIMITS.get(name, 0)}}
                             for i, name in enumerate(USERS)])
    if path in ("System/Info", "System/Info/Public"):
        return JSONResponse({"ServerName": "Demo", "Version": "4.9", "Id": SERVER})
    if path == "Library/VirtualFolders":
        return JSONResponse([{"Id": "1", "Name": "Movies", "CollectionType": "movies"},
                             {"Id": "2", "Name": "Series", "CollectionType": "tvshows"}])
    if path.startswith("Users/") and path.endswith("/Items"):
        used = USED if path == "Users/u0/Items" else []
        return JSONResponse({"Items": used, "TotalRecordCount": len(used)})
    if path == "Items" and query.get("IncludeItemTypes") == "Episode" and "Size" in query.get("Fields", ""):
        return JSONResponse({"Items": EPISODES, "TotalRecordCount": len(EPISODES)})
    if path == "Items":
        types = (query.get("IncludeItemTypes") or "Movie,Series").replace("Episode", "Series").split(",")
        found = [i for i in CATALOG if i["Type"] in types]
        if query.get("Ids"):
            found = [i for i in CATALOG if i["Id"] in query["Ids"].split(",")]
        if query.get("SortBy") == "DateCreated":
            found.sort(key=lambda i: i["DateCreated"], reverse=True)
        start = int(query.get("StartIndex", 0))
        return JSONResponse({"Items": found[start:start + int(query.get("Limit", 100))], "TotalRecordCount": len(found)})
    return Response(status_code=404)
