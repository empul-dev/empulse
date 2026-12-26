"""Remembered results must never outlive a change of the database, nor block the server."""

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from empulse import database
from empulse.db import history as history_db, stats as stats_db
from empulse.period import Period
from empulse.play_scope import EVERYONE
from tests.test_web import client  # noqa: F401

PLAY = {
    "session_key": "s", "user_id": "u1", "user_name": "Alice", "item_id": "m1", "item_name": "Heat",
    "item_type": "Movie", "duration_seconds": 3600,
}


def play_now():
    now = datetime.now(timezone.utc).isoformat()
    return {**PLAY, "started_at": now, "stopped_at": now}


def record_queries(monkeypatch):
    """A list that every statement reading plays is added to."""
    seen = []
    execute = aiosqlite.Connection.execute

    def recording(self, sql, *args):
        if "recorded_plays" in sql or "counted_plays" in sql:
            seen.append(sql)
        return execute(self, sql, *args)

    monkeypatch.setattr(aiosqlite.Connection, "execute", recording)
    return seen


async def test_a_chart_is_computed_once_until_a_play_is_added_or_deleted(client, monkeypatch):  # noqa: F811
    db = client._test_db
    seen = record_queries(monkeypatch)

    async def plays():
        r = await client.get("/api/charts/plays-by-type?days=7")
        assert r.headers["content-type"] == "application/json"
        return {row["item_type"]: row["plays"] for row in r.json()}

    assert [await plays(), await plays()] == [{}, {}]
    assert len(seen) == 1
    play_id = await history_db.insert_history_returning_id(db, play_now())
    assert [await plays(), await plays()] == [{"Movie": 1}] * 2
    assert len(seen) == 2
    assert (await client.delete(f"/api/history/{play_id}", headers={"Origin": "http://test"})).status_code == 204
    assert await plays() == {}


async def test_periods_and_metrics_are_kept_apart(client):  # noqa: F811
    await history_db.insert_history(client._test_db, play_now())
    for days in (3, 9, 3):
        assert len((await client.get(f"/api/charts/daily-plays?days={days}")).json()) == days


async def test_a_change_by_another_connection_is_seen(tmp_path, monkeypatch):
    path = tmp_path / "empulse.db"
    monkeypatch.setattr(database.settings, "db_path", str(path))
    monkeypatch.setattr(database, "_db", None)
    await database.init_db()
    try:
        period = Period.last(7)
        assert await stats_db.get_top_users(database.get_db(), EVERYONE, period) == []
        async with aiosqlite.connect(path) as other:
            await history_db.insert_history(other, play_now())
        assert [u["user_name"] for u in await stats_db.get_top_users(database.get_db(), EVERYONE, period)] == ["Alice"]
    finally:
        await database.close_db()


async def test_changing_a_result_does_not_change_the_next_one(db):
    await history_db.insert_history(db, play_now())
    first = await stats_db.get_recently_watched(db, EVERYONE)
    first[0]["item_name"] = "changed"
    assert (await stats_db.get_recently_watched(db, EVERYONE))[0]["item_name"] == "Heat"


# SQLite calls Python functions such as local_date while it holds the lock of the connection.
# Touching that lock from the event loop stops the whole process, so this runs in its own.
LOAD = """
import asyncio, aiosqlite
from datetime import datetime, timedelta, timezone
from empulse.database import SCHEMA
from empulse.db import stats
from empulse.period import Period, register_sql_functions
from empulse.play_scope import EVERYONE

async def main():
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    await register_sql_functions(db)
    await db.executescript(SCHEMA)
    now = datetime.now(timezone.utc)
    times = [(now - timedelta(minutes=i)).isoformat() for i in range(5000)]
    await db.executemany(
        "INSERT INTO history (session_key, user_id, started_at, stopped_at, duration_seconds)"
        " VALUES ('s', 'u1', ?1, ?1, 3600)", [(t,) for t in times])
    period = Period.last(30)

    async def chart(query):
        for _ in range(15):
            await query(db, EVERYONE, period)
            await db.execute("UPDATE history SET watched = 1 WHERE id = 1")

    async def cards():
        for _ in range(300):
            await stats.get_top_users(db, EVERYONE, period)

    await asyncio.gather(chart(stats.get_plays_per_day), chart(stats.get_watch_heatmap), cards(), cards(), cards())
    await db.close()

asyncio.run(main())
"""


def test_charts_and_cached_results_at_the_same_time_do_not_block_each_other():
    subprocess.run([sys.executable, "-c", LOAD], cwd=Path(__file__).parent.parent, check=True, timeout=30)
