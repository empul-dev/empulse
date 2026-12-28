"""seed.py: fill the database at DB_PATH with a year of invented plays."""

import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

from empulse import database
from empulse.db import history as history_db

from demo_emby import USERS
from titles import TITLES

DAYS = 365
# Client, device, address (100.64.0.0/10 is private, but Empulse counts it as remote), chance that it transcodes, and why
CLIENTS = [
    ("Emby for LG", "Living room", "192.168.1.20", 0.08, ["AudioCodecNotSupported"]),
    ("Emby for Android TV", "Bedroom", "192.168.1.34", 0.1, ["SubtitleCodecNotSupported"]),
    ("Emby for iOS", "iPhone", "100.101.12.7", 0.5, ["ContainerBitrateExceedsLimit"]),
    ("Emby Web", "Chrome", "100.88.4.31", 0.65, ["VideoCodecNotSupported", "AudioCodecNotSupported"]),
    ("Emby for Apple TV", "Apple TV", "192.168.1.41", 0.12, ["SubtitleCodecNotSupported", "ContainerNotSupported"]),
    ("Emby for Samsung", "Kitchen", "192.168.1.52", 0.2, ["VideoCodecNotSupported"]),
]
SERIES = [key for key, title in TITLES.items() if title[1] == "Series"]
MOVIES = [key for key, title in TITLES.items() if title[1] == "Movie"]
HOURS = [0.6, 0.3, 0.1, 0, 0, 0, 0.1, 0.3, 0.5, 0.6, 0.8, 1, 1.2, 1.3, 1.5, 1.8, 2, 2.6, 3.8, 6, 8.5, 8, 5, 2.2]


def play(user: int, started: datetime, key: str, episode: int) -> tuple[dict, datetime]:
    name, kind, year, minutes, _ = TITLES[key]
    client, device, ip, transcodes, reasons = CLIENTS[(user + random.choice([0, 0, 0, 1])) % len(CLIENTS)]
    transcode = random.random() < transcodes
    complete = random.random() < 0.86
    seconds = int(minutes * 60 * (random.uniform(0.94, 1) if complete else random.uniform(0.25, 0.8)))
    height, bitrate = random.choice([(2160, 18_000_000), (1080, 9_000_000), (1080, 6_000_000), (720, 3_000_000)])
    reason = random.choice(reasons)
    video_direct = not transcode or reason in ("AudioCodecNotSupported", "ContainerNotSupported")
    audio_direct = not transcode or reason in ("SubtitleCodecNotSupported", "ContainerNotSupported")
    if not video_direct:
        height, bitrate = 2160, 18_000_000  # converted to 1080p
    info = {
        "video": {"codec": "HEVC" if height == 2160 else "H264", "height": height, "width": height * 16 // 9, "bitrate": bitrate,
                  "framerate": 24.0, "bit_depth": 10 if height == 2160 else 8, "video_range": "HDR 10" if height == 2160 else "SDR"},
        "audio": {"codec": "EAC3", "channels": 6, "bitrate": 640_000, "sample_rate": 48_000, "language": "eng"},
        "media": {"container": "MKV", "bitrate": bitrate + 640_000, "resolution": f"{height}p"},
    }
    if transcode:
        video, audio = info["video"], info["audio"]
        info["transcode"] = {
            "container": "TS", "reasons": [reason], "is_video_direct": video_direct, "is_audio_direct": audio_direct,
            **({"video_codec": video["codec"], "width": video["width"], "height": height, "video_bitrate": bitrate} if video_direct
               else {"video_codec": "H264", "width": 1920, "height": 1080, "video_bitrate": 4_800_000}),
            **({"audio_codec": "EAC3", "audio_channels": 6, "audio_bitrate": audio["bitrate"]} if audio_direct
               else {"audio_codec": "AAC", "audio_channels": 2, "audio_bitrate": 192_000}),
        }
        info["transcode"]["bitrate"] = info["transcode"]["video_bitrate"] + info["transcode"]["audio_bitrate"]
    row = {
        "session_key": f"{user}-{started.timestamp()}", "user_id": f"u{user}", "user_name": USERS[user],
        "client": client, "device_name": device, "ip_address": ip, "item_id": key, "item_name": name, "item_type": kind,
        "year": year, "runtime_ticks": minutes * 600_000_000, "progress_ticks": seconds * 10_000_000,
        "play_method": "Transcode" if transcode else "DirectPlay",
        "video_decision": "Direct Play" if not transcode else "Direct Stream" if video_direct else "Transcode",
        "audio_decision": "Direct Play" if not transcode else "Direct Stream" if audio_direct else "Transcode",
        "stream_info": json.dumps(info),
        "started_at": started.isoformat(), "stopped_at": (started + timedelta(seconds=seconds)).isoformat(),
        "duration_seconds": seconds, "percent_complete": round(seconds / minutes / 0.6, 1), "watched": int(complete),
    }
    if kind == "Series":
        row |= {"item_id": f"{key}{episode:03d}", "item_name": f"Episode {episode % 10 + 1}", "item_type": "Episode",
                "series_name": name, "series_id": key, "season_number": episode // 10 + 1, "episode_number": episode % 10 + 1}
    return row, started + timedelta(seconds=seconds + 60)


async def main() -> None:
    random.seed(7)
    await database.init_db()
    db = database.get_db()
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    episodes: dict[tuple[int, str], int] = {}
    for day in range(DAYS, -1, -1):
        date = today - timedelta(days=day)
        for user in range(len(USERS)):
            weekend = 1.35 if date.weekday() >= 4 else 1
            if random.random() > (0.72 - user * 0.06) * weekend * (0.75 if date.month in (6, 7, 8) else 1):
                continue
            hour = random.choices(range(24), HOURS)[0] if day else 9 + user % 4  # today, before the picture is taken
            start = date.replace(hour=hour, minute=random.randrange(60))
            if random.random() < 0.3:
                sitting = [random.choice(MOVIES)]
            else:
                favourites = [SERIES[(user + i) % len(SERIES)] for i in range(len(SERIES))]
                sitting = random.choices(favourites, [8, 5, 3, 2, *[1] * (len(SERIES) - 4)]) * random.choice([1, 1, 2, 2, 3])
            for key in sitting:
                episodes[user, key] = episodes.get((user, key), -1) + 1
                row, start = play(user, start, key, episodes[user, key] % 40)
                if start > datetime.now(timezone.utc):
                    break
                await history_db.insert_history(db, row)
    await db.commit()
    await database.close_db()


asyncio.run(main())
