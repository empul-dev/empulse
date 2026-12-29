"""Users who no longer exist in Emby: noticing them and deleting their data."""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from empulse import database
from empulse.activity.poller import SessionPoller
from empulse.backups import backup_root, validate_backup
from empulse.db import users as users_db
from empulse.db.display import get_own_choice, save_own_choice
from empulse.emby.client import EmbyClient
from empulse.emby.models import EmbyUser
from empulse.emby.server import EmbyServer
from empulse.play_scope import EVERYONE
from empulse.removed_users import RemovedUsers
from empulse.safe_write import ChangeError
from empulse.web.auth import COOKIE_NAME, create_session_token, hash_token
from tests.test_play_time_repair import add_play, live, sessions  # noqa: F401
from tests.test_web import client  # noqa: F401


def on(server, *names):
    """The answer of an Emby server with these users."""
    return [EmbyUser(Id=name, Name=name.title(), ServerId=server) for name in names]


async def sync(db, server, *names):
    """What the hourly sync does with the users."""
    await users_db.mark_and_log_out_removed_users(db, on(server, *names))
    await add_users(db, *names, server_id=server)


async def add_users(db, *names, **extra):
    for name in names:
        await users_db.upsert_user(db, {"is_first_server": True,
            "emby_user_id": name, "username": name.title(), "is_admin": 0,
            "thumb_url": None, "last_seen": None, **extra,
        })


async def add_login(db, user_id):
    now = datetime.now(timezone.utc)
    token = create_session_token("testsecret", user_id, "viewer")
    await db.execute(
        "INSERT INTO login_sessions (token_hash, emby_user_id, username, role, created_at, expires_at) "
        "VALUES (?, ?, ?, 'viewer', ?, ?)",
        [hash_token(token), user_id, user_id, now.isoformat(), (now + timedelta(days=1)).isoformat()],
    )
    await db.commit()
    return token


async def status(db):
    return dict([tuple(r) for r in await db.execute_fetchall(
        "SELECT emby_user_id, presence FROM users")])


async def rows(db, table):
    return [dict(r) for r in await db.execute_fetchall(f"SELECT * FROM {table}")]


class TestStatus:
    async def test_missing_user_is_removed_and_logged_out(self, db):
        await add_users(db, "ann", "ben")
        for user in ("ann", "ben", None):
            await add_login(db, user or "__admin__")
        await sync(db, "A", "ann")
        assert await status(db) == {"ann": "present", "ben": "removed"}
        assert [r["revoked"] for r in await rows(db, "login_sessions")] == [0, 1, 0]

    async def test_user_who_is_back_is_present(self, db):
        await add_users(db, "ann", "ben")
        await sync(db, "A", "ann")
        await sync(db, "A", "ann", "ben")
        assert await status(db) == {"ann": "present", "ben": "present"}

    async def test_empty_answer_changes_nothing(self, db):
        await add_users(db, "ann")
        assert not await users_db.mark_and_log_out_removed_users(db, [])
        assert not await users_db.mark_and_log_out_removed_users(db, on(None, "zoe"))
        assert await status(db) == {"ann": "present"}

    async def test_other_server_and_back(self, db):
        await add_users(db, "ann", "ben", "cat")  # known from before server IDs were stored
        await sync(db, "A", "ann", "cat")
        await add_login(db, "ann")
        for _ in range(3):
            await sync(db, "B", "zoe")
            # Ben was removed before, but that cannot be checked here
            assert await status(db) == {
                "ann": "other_server", "ben": "other_server", "cat": "other_server", "zoe": "present"}
        assert (await rows(db, "login_sessions"))[0]["revoked"] == 0

        for _ in range(3):
            await sync(db, "A", "ann")
            assert await status(db) == {
                "ann": "present", "ben": "removed", "cat": "removed", "zoe": "other_server"}

    async def test_server_change_before_server_ids_were_stored(self, db):
        await add_users(db, "ann", "ben")
        for _ in range(2):
            await sync(db, "B", "zoe")
            assert await status(db) == {"ann": "other_server", "ben": "other_server", "zoe": "present"}

    async def test_same_users_with_a_new_server_id(self, db):
        await sync(db, "A", "ann", "ben")
        for _ in range(2):
            await sync(db, "A2", "ann")
            assert await status(db) == {"ann": "present", "ben": "removed"}

    @pytest.mark.parametrize("known_ids", [True, False])
    async def test_login_before_the_sync_on_another_server(self, db, known_ids):
        await add_users(db, "ann", "ben", server_id="A" if known_ids else None)
        await add_login(db, "ann")
        await add_users(db, "zoe", server_id="B")  # as the login does
        for _ in range(2):
            await sync(db, "B", "zoe")
            assert await status(db) == {"ann": "other_server", "ben": "other_server", "zoe": "present"}
        assert (await rows(db, "login_sessions"))[0]["revoked"] == 0

        await add_users(db, "ann", server_id="A")  # logs in on the earlier server again
        for _ in range(2):
            await sync(db, "A", "ann", "ben")
            assert await status(db) == {"ann": "present", "ben": "present", "zoe": "other_server"}

    async def test_login_before_the_first_sync_with_server_ids(self, db):
        await add_users(db, "ann", "ben")
        await add_users(db, "ann", server_id="A")
        await sync(db, "A", "ann")
        assert await status(db) == {"ann": "present", "ben": "removed"}

    async def test_sync_marks_users(self, db, monkeypatch):
        monkeypatch.setattr(database, "_db", db)
        await add_users(db, "ann", "ben")
        emby = AsyncMock()
        emby.server_id = "A"
        emby.get_server_info = AsyncMock(return_value={})
        emby.get_libraries.return_value = []
        emby.get_user_image_url = lambda user_id: ""
        emby.get_users.return_value = on("A", "ann", "cat")
        poller = SessionPoller(emby, None, None)
        await poller._sync_metadata()
        expected = {"ann": "present", "ben": "removed", "cat": "present"}
        assert await status(db) == expected
        emby.get_users.side_effect = httpx.ConnectError("down")
        await poller._sync_metadata()
        assert await status(db) == expected


@pytest.fixture
def emby():
    return SimpleNamespace(get_users=AsyncMock(return_value=on("A", "ann")))


@pytest.fixture
def removed(live, sessions, tmp_path, emby):  # noqa: F811
    return RemovedUsers(tmp_path / "empulse.db", "secret", sessions, emby)


def backups(tmp_path):
    return sorted(backup_root((tmp_path / "empulse.db").resolve()).glob("deletion-*"))


async def fill(db):
    await add_users(db, "ann", "ben")
    plays = {u: await add_play(db, elapsed=3600, counted=3600, user_id=u, user_name=u) for u in ("ann", "ben")}
    for user in plays:
        await add_login(db, user)
        await db.execute("INSERT INTO review_hidden VALUES (?, 'Movie', 'i1', 'Some Movie', 2024)", [user])
    # One repair of both users, one of Ben alone
    await db.executemany("INSERT INTO play_time_repairs (id, created_at) VALUES (?, 'now')", [(1,), (2,)])
    await db.executemany(
        "INSERT INTO play_time_changes (repair_id, history_id, old_seconds, new_seconds) VALUES (?, ?, 9, 1)",
        [(1, plays["ann"]), (1, plays["ben"]), (2, plays["ben"])],
    )
    await db.commit()
    return plays


class TestDelete:
    async def test_deletes_everything_of_this_user_only(self, live, removed, tmp_path):  # noqa: F811
        plays = await fill(live)
        for user in ("ann", "ben"):
            await save_own_choice(live, user, {"language": "de"})
        await users_db.get_all_users(live, EVERYONE)  # remembered result must not survive

        await removed.delete("ben")

        assert [(u["emby_user_id"], u["total_plays"]) for u in await users_db.get_all_users(live, EVERYONE)] == [("ann", 1)]
        assert [r["user_id"] for r in await rows(live, "history")] == ["ann"]
        assert [r["user_id"] for r in await rows(live, "review_hidden")] == ["ann"]
        assert [r["emby_user_id"] for r in await rows(live, "login_sessions")] == ["ann"]
        assert [r["id"] for r in await rows(live, "play_time_repairs")] == [1]
        assert [r["history_id"] for r in await rows(live, "play_time_changes")] == [plays["ann"]]
        assert [(await get_own_choice(live, user))["language"] for user in ("ann", "ben")] == ["de", None]
        [backup] = backups(tmp_path)
        validate_backup(backup)
        saved = sqlite3.connect(backup / "database.sqlite3")
        assert saved.execute("SELECT COUNT(*) FROM history WHERE user_id = 'ben'").fetchone() == (1,)
        saved.close()

    async def test_no_table_with_user_data_is_forgotten(self, live):  # noqa: F811
        found = {
            (table["name"], column["name"])
            for table in await rows(live, "sqlite_master") if table["type"] == "table"
            for column in await live.execute_fetchall(f"PRAGMA table_info({table['name']})")
            if "user" in column["name"] and column["name"].endswith("id")
        }
        # sessions is not used
        assert found == {
            ("users", "emby_user_id"), ("history", "user_id"), ("login_sessions", "emby_user_id"),
            ("review_hidden", "user_id"), ("play_origins", "user_id"), ("sessions", "user_id"),
        }

    async def test_only_the_last_backup_is_kept(self, live, removed, tmp_path):  # noqa: F811
        await add_users(live, "ann", "ben", "cat")
        await removed.delete("ben")
        first = backups(tmp_path)
        await removed.delete("cat")
        assert len(backups(tmp_path)) == 1 and backups(tmp_path) != first

    @pytest.mark.parametrize("answer", [
        [],
        httpx.ConnectError("down"),
        on("A", "ann", "ben"),  # back again
        on("B", "zoe"),  # another server
    ])
    async def test_refused_unless_emby_confirms(self, live, removed, emby, tmp_path, answer):  # noqa: F811
        await fill(live)
        if isinstance(answer, Exception):
            await sync(live, "A", "ann")
            emby.get_users.side_effect = answer
        else:
            emby.get_users.return_value = answer
        with pytest.raises(ChangeError):
            await removed.delete("ben")
        assert len(await rows(live, "history")) == 2
        assert backups(tmp_path) == []

    async def test_marked_user_is_locked_on_another_server(self, live, removed, emby, tmp_path):  # noqa: F811
        await fill(live)
        await sync(live, "A", "ann")
        emby.get_users.return_value = on("B", "zoe")
        with pytest.raises(ChangeError):
            await removed.delete("ben")
        assert len(await rows(live, "history")) == 2
        assert backups(tmp_path) == []

    async def test_refused_while_streaming(self, live, removed, sessions, tmp_path):  # noqa: F811
        await fill(live)
        sessions.update_session("s", {"user_id": "ben"})
        with pytest.raises(ChangeError, match="Still streaming"):
            await removed.delete("ben")
        assert len(await rows(live, "history")) == 2

    async def test_stream_that_starts_during_the_backup(
        self, live, removed, sessions, tmp_path, monkeypatch  # noqa: F811
    ):
        await fill(live)
        from empulse import safe_write
        create = safe_write.create_backup

        def slow(*args):
            sessions.update_session("s", {"user_id": "ben"})
            return create(*args)

        monkeypatch.setattr(safe_write, "create_backup", slow)
        with pytest.raises(ChangeError, match="Still streaming"):
            await removed.delete("ben")
        assert len(await rows(live, "history")) == 2
        assert backups(tmp_path) == []

    async def test_no_backup_no_deletion(self, live, removed, monkeypatch):  # noqa: F811
        await fill(live)

        def full_disk(*args):
            raise OSError("full")

        monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
        with pytest.raises(ChangeError, match="backup failed"):
            await removed.delete("ben")
        assert len(await rows(live, "history")) == 2

    async def test_second_click_does_nothing(self, live, removed):  # noqa: F811
        await fill(live)
        results = await asyncio.gather(
            removed.delete("ben"), removed.delete("ben"), return_exceptions=True)
        assert [type(r) for r in results] == [type(None), ChangeError]


class TestPage:
    async def test_label_button_and_question(self, client):  # noqa: F811
        db = client._test_db
        await add_users(db, "ann", "ben")
        await add_play(db, elapsed=3600, counted=3600, user_id="ben")
        page = (await client.get("/users")).text
        assert "Not in Emby" not in page and 'class="delete-user"' not in page

        await sync(db, "A", "ann")
        page = (await client.get("/users")).text
        assert page.count("Not in Emby") == page.count('class="delete-user"') == 1
        assert (
            'data-question="Delete all data of Ben from Empulse? '
            '1 play will also disappear from the statistics."'
        ) in page

    async def test_question_names_the_new_user_and_escapes(self, client):  # noqa: F811
        db = client._test_db
        await add_users(db, "old", "new", username='B"<n')
        await users_db.mark_and_log_out_removed_users(db, on("A", "new"))
        page = (await client.get("/users")).text
        assert (
            'data-question="Delete all data of B&#34;&lt;n from Empulse? '
            'Another user named B&#34;&lt;n still exists in Emby and is not affected."'
        ) in page

    async def test_other_server(self, client):  # noqa: F811
        await add_users(client._test_db, "ann")
        await sync(client._test_db, "B", "zoe")
        page = (await client.get("/users")).text
        assert "Is this another server?" in page
        assert "Not in Emby" not in page and 'class="delete-user"' not in page

        await sync(client._test_db, "A", "ann")
        assert "Is this another server?" not in (await client.get("/users")).text

    async def test_viewers_neither_see_nor_delete(self, client):  # noqa: F811
        db = client._test_db
        await add_users(db, "ann", "ben")
        await sync(db, "A", "ann")
        client._test_app.state.removed_users = service = SimpleNamespace(delete=AsyncMock())
        client.cookies.set(COOKIE_NAME, await add_login(db, "ann"))
        assert "Not in Emby" not in (await client.get("/users")).text
        r = await client.delete("/api/users/ben", headers={"origin": "http://test"})
        assert r.status_code == 403
        service.delete.assert_not_called()

    async def test_api_answers(self, client):  # noqa: F811
        client._test_app.state.removed_users = service = SimpleNamespace(delete=AsyncMock())
        headers = {"origin": "http://test"}
        assert (await client.delete("/api/users/ben", headers=headers)).status_code == 200
        service.delete.assert_awaited_once_with("ben")
        service.delete.side_effect = ChangeError("Still streaming. Try again later.")
        r = await client.delete("/api/users/ben", headers=headers)
        assert (r.status_code, r.json()) == (409, {"error": "Still streaming. Try again later."})


async def test_login_stores_the_server(client):  # noqa: F811
    client._test_app.state.emby_client = AsyncMock()
    client._test_app.state.emby_client.authenticate_user.return_value = {
        "user_id": "zoe", "username": "Zoe", "is_admin": True, "server_id": "B"}
    await client.post("/login", data={"username": "Zoe", "password": "x"}, headers={"origin": "http://test"})
    assert [(r["server_id"], r["presence"]) for r in await rows(client._test_db, "users")] == [("B", "present")]


@pytest.mark.parametrize("answer", [
    {"User": {"Id": "zoe", "Name": "Zoe", "ServerId": "B"}},
    {"User": {"Id": "zoe", "Name": "Zoe"}, "ServerId": "B"},
])
async def test_server_of_a_login(answer):
    emby = EmbyClient(EmbyServer("http://localhost:8096"))
    await emby.close()
    emby._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=answer)))
    assert (await emby.authenticate_user("Zoe", "x"))["server_id"] == "B"
    await emby.close()


async def test_column_is_added_to_older_databases(live):  # noqa: F811
    await live.execute("ALTER TABLE users DROP COLUMN presence")
    await live.execute("ALTER TABLE users DROP COLUMN server_id")
    await live.execute("INSERT INTO users (emby_user_id) VALUES ('ann')")
    await database._migrate(live)
    assert await status(live) == {"ann": "present"}
