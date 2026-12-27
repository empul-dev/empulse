"""load.py <port> <seconds> <database> [path ...]: requests over many connections while plays are recorded.

One raw connection each, because the pool of an HTTP client makes requests wait by itself.
The writes outdate the cached results; without them hardly any query would run. Further paths, such as
those of a changed query, are asked besides the usual ones.
"""

import asyncio
import sqlite3
import sys
import time

import httpx

PATHS = [
    "/api/charts/plays-by-location?days=365",
    "/api/charts/plays-by-location?days=365",
    "/api/charts/plays-by-type?days=30",
    "/api/now-playing",
    "/api/now-playing",
    "/api/stats-cards?days=30",
    "/api/unwatched-table",
    "/api/cleanup-table",
    "/history",
    "/api/transcode-causes?days=365",
]
ANSWER_LIMIT = 15  # seconds
WRITE_EVERY = 0.1  # seconds


async def ask(port: int, path: str, cookie: str, end: float) -> list[float]:
    """Milliseconds of every answer until *end*."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=2**22)
    request = f"GET {path} HTTP/1.1\r\nHost: bench\r\nCookie: {cookie}\r\n\r\n".encode()
    times = []
    while time.monotonic() < end:
        started = time.perf_counter()
        writer.write(request)
        async with asyncio.timeout(ANSWER_LIMIT):
            status, *lines = (await reader.readuntil(b"\r\n\r\n")).decode().lower().split("\r\n")
            if " 200 " not in f"{status} ":
                raise RuntimeError(status)
            headers = dict(line.split(": ", 1) for line in lines if line)
            await reader.readexactly(int(headers["content-length"]))
        times.append((time.perf_counter() - started) * 1000)
    writer.close()
    return sorted(times)


async def record_plays(database: str, end: float) -> None:
    db, reader = sqlite3.connect(database), sqlite3.connect(database)

    def version() -> int:  # what db/cached.py looks at
        return reader.execute("PRAGMA data_version").fetchone()[0]

    before = version()
    while time.monotonic() < end:
        # A real change: SQLite does not write a row that stays the same, and nothing would be outdated
        db.execute("UPDATE history SET watched = 1 - watched WHERE id = 1")
        db.commit()
        if version() == before:
            raise RuntimeError("the writes do not outdate the cached results, so the times would mean nothing")
        before = version()
        await asyncio.sleep(WRITE_EVERY)
    db.close()
    reader.close()


async def main(port: int, seconds: float, database: str, more: list[str]) -> bool:
    base = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=base, timeout=60) as client:
        client.post("/login", data={"password": "bench"}, headers={"Origin": base})
        cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
        paths = [path for path in PATHS + more if client.get(path).status_code != 404]  # an earlier version may lack some
    end = time.monotonic() + seconds
    writes = asyncio.create_task(record_plays(database, end))
    results = await asyncio.gather(*(ask(port, path, cookie, end) for path in paths), return_exceptions=True)
    await writes
    print(f"port {port}")
    for path, times in zip(paths, results):
        if isinstance(times, BaseException):
            print(f"  FAILED {path}: {times!r}")
        else:
            print(f"  n={len(times):5d}  median={times[len(times) // 2]:7.1f} ms  max={times[-1]:6.0f} ms  {path}")
    return not any(isinstance(times, BaseException) for times in results)


if __name__ == "__main__":
    sys.exit(not asyncio.run(main(int(sys.argv[1]), float(sys.argv[2]), sys.argv[3], sys.argv[4:])))
