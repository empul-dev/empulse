"""A write that fails because of another connection must not keep later ones from succeeding."""

import aiosqlite
import pytest

from empulse import database
from empulse.db import history as history_db, stats as stats_db
from empulse.period import Period
from empulse.play_scope import EVERYONE
from tests.test_cached_results import play_now


@pytest.fixture
async def path(tmp_path, monkeypatch):
    path = tmp_path / "empulse.db"
    monkeypatch.setattr(database.settings, "db_path", str(path))
    monkeypatch.setattr(database, "_db", None)
    await database.init_db()
    yield path
    await database.close_db()


async def record_a_play(db):
    await history_db.insert_history(db, play_now())


async def revoke_sessions(db):
    await db.executemany("DELETE FROM login_sessions WHERE emby_user_id = ?", [("u1",)])
    await db.commit()


@pytest.mark.parametrize("write", [record_a_play, revoke_sessions])
async def test_writes_work_again_once_the_query_that_blocked_them_is_read(path, write):
    db = database.get_db()
    for _ in range(3):
        await record_a_play(db)

    async def plays():
        return (await stats_db.get_top_users(db, EVERYONE, Period.last(7)))[0]["plays"]

    assert await plays() == 3
    async with db.execute("SELECT id FROM history") as unread:
        await unread.fetchone()
        async with aiosqlite.connect(path) as other:
            await record_a_play(other)
        with pytest.raises(aiosqlite.OperationalError, match="locked"):
            await write(db)
        assert len(await unread.fetchall()) == 2  # its reader is not disturbed

    assert await plays() == 4  # what the other connection wrote
    await record_a_play(db)
    assert await plays() == 5
