"""A server from before several were supported, which is now added as a further one."""

import re

import pytest

from empulse import database
from empulse.backups import backup_root, validate_backup
from empulse.db import servers as servers_db, users as users_db
from empulse.db.display import get_own_choice, save_own_choice
from empulse.db.servers import OtherServers
from empulse.emby.server import KnownServer, UnknownServerError
from empulse.returning_server import ReturningServer
from empulse.safe_write import ChangeError
from tests.test_play_time_repair import add_play, live, sessions  # noqa: F401
from tests.test_servers import add_user, answers, rows


@pytest.fixture
def returning(live, sessions, tmp_path):  # noqa: F811
    return ReturningServer(tmp_path / "empulse.db", "secret", sessions)


def backups(tmp_path):
    return sorted(backup_root((tmp_path / "empulse.db").resolve()).glob("server-*"))


async def fill(db, server_of_ben="B"):
    """Ann on server A and Ben on server B, who played different titles under the same IDs."""
    await add_user(db, "ann", "A")
    await add_user(db, "ben", server_of_ben)
    await servers_db.add_earlier_servers(db)
    for user, movie, show in (("ann", "Heat", "Lost"), ("ben", "Alien", "Dark")):
        await add_play(db, elapsed=3600, counted=3600, user_id=user, item_id="10", item_name=movie, year=1990)
        await add_play(db, elapsed=3600, counted=3600, user_id=user, item_id="11", item_name="Pilot",
                       item_type="Episode", series_id="12", series_name=show)
        await db.execute("INSERT INTO review_hidden VALUES (?, 'Movie', '10', ?, 1990)", [user, movie])
        await db.execute(
            "INSERT INTO play_origins VALUES (?, 1, ?, 'now')", [f"2025-01-01 10:00:00.5|{user}|10", user])
        await db.execute(
            "INSERT INTO movie_identity VALUES ('10', ?, 1990, ?, '10', 'emby', '', ?)",
            [movie, f"tmdb:{movie}", user == "ann"])
        await db.execute("INSERT INTO series_identity VALUES ('12', ?, ?)", [show, f"New {show}"])
        await db.execute("INSERT INTO readded_series VALUES ('12', ?, '50')", [f"New {show}"])
        await users_db.set_user_enabled(db, user, True)
    await servers_db.assign_plays(db)
    await db.commit()


class TestRecognise:
    @pytest.mark.parametrize("server_of_ben", ["B", None])  # None: from before server IDs were stored
    async def test_gets_its_old_data_back_under_new_ids(self, live, returning, tmp_path, server_of_ben):  # noqa: F811
        await fill(live, server_of_ben)
        choice = {"language": "de", "date_format": "DD.MM.YYYY", "time_format": "12h", "week_start": "sunday"}
        await save_own_choice(live, "ben", choice)

        server = await servers_db.recognise(
            live, "B", answers("ben"), others=OtherServers(frozenset("A")), is_first=False, give_prefix=returning.give_prefix)

        assert server == KnownServer(2, "s2-")
        assert await servers_db.recognise(live, "B", answers()) == server
        assert await get_own_choice(live, "s2-ben") == choice
        assert await rows(live, "SELECT emby_user_id, server_id, enabled FROM users ORDER BY id") == [
            ("ann", "A", 1), ("s2-ben", "B", 1)]
        assert await rows(live, "SELECT user_id, item_id, series_id, server_id FROM history ORDER BY id") == [
            ("ann", "10", None, 1), ("ann", "11", "12", 1),
            ("s2-ben", "s2-10", None, 2), ("s2-ben", "s2-11", "s2-12", 2)]
        assert await rows(live, "SELECT user_id, item_id, title FROM review_hidden ORDER BY user_id") == [
            ("ann", "10", "Heat"), ("s2-ben", "s2-10", "Alien")]
        assert await rows(live, "SELECT origin, user_id FROM play_origins ORDER BY user_id") == [
            ("2025-01-01 10:00:00.5|ann|10", "ann"), ("2025-01-01 10:00:00.5|s2-ben|s2-10", "s2-ben")]
        assert await rows(live, "SELECT series_name, movie_key, link_id FROM counted_plays ORDER BY id") == [
            (None, "tmdb:Heat", "10"), ("New Lost", "item:11", "11"),
            (None, "tmdb:Alien", "s2-10"), ("New Dark", "item:s2-11", "s2-11")]
        assert await rows(live, "SELECT item_id, title FROM movie_identity ORDER BY title") == [
            ("s2-10", "Alien"), ("10", "Heat")]
        assert await rows(live, "SELECT series_id, series_name FROM series_identity ORDER BY series_name") == [
            ("s2-12", "Dark"), ("12", "Lost")]
        assert await rows(live, "SELECT * FROM readded_series") == []  # 50 could be from either
        [backup] = backups(tmp_path)
        validate_backup(backup)

    async def test_no_id_of_the_server_is_forgotten(self, live):  # noqa: F811
        """A new column with IDs has to be added to returning_server.py."""
        found = {
            (table, column[1])
            for (table,) in await rows(live, "SELECT name FROM sqlite_master WHERE type = 'table'")
            for column in await rows(live, f"PRAGMA table_info({table})")
            if re.fullmatch(r"(emby_)?(user|item|series|library|link|current)_id|movie_key|origin|thumb_url", column[1])
        }
        assert found == {
            ("users", "emby_user_id"), ("users", "thumb_url"), ("libraries", "emby_library_id"),
            ("history", "user_id"), ("history", "item_id"), ("history", "series_id"),
            ("movie_identity", "item_id"), ("movie_identity", "movie_key"), ("movie_identity", "link_id"),
            ("series_identity", "series_id"), ("readded_series", "series_id"), ("readded_series", "current_id"),
            ("review_hidden", "user_id"), ("review_hidden", "item_id"),
            ("play_origins", "origin"), ("play_origins", "user_id"), ("login_sessions", "emby_user_id"),
            # emptied at every start
            ("sessions", "user_id"), ("sessions", "item_id"), ("sessions", "series_id"),
        }

    async def test_titles_both_servers_played_stay_grouped(self, live, returning):  # noqa: F811
        await fill(live)
        await live.execute("DELETE FROM movie_identity")
        await live.execute("UPDATE history SET item_name = 'Heat' WHERE item_type = 'Movie'")
        await live.execute("INSERT INTO movie_identity VALUES ('10', 'Heat', 1990, 'item:10', '10', 'emby', '', 1)")
        await live.commit()
        await servers_db.recognise(
            live, "B", answers("ben"), others=OtherServers(frozenset("A")), is_first=False, give_prefix=returning.give_prefix)
        # Without a provider ID, only the server itself says which movie it is
        assert await rows(live, "SELECT movie_key, link_id FROM counted_plays WHERE item_type = 'Movie' ORDER BY id") == [
            ("item:10", "10"), ("item:s2-10", "s2-10")]
        assert await rows(live, "SELECT item_id, current FROM movie_identity ORDER BY item_id") == [
            ("10", 1), ("s2-10", 0)]

    @pytest.mark.parametrize("first, moved", [("A", "B"), ("B", "A")])
    async def test_a_title_hidden_for_a_linked_user_keeps_its_own_server(self, live, returning, first, moved):  # noqa: F811
        """Ann is on A and Ben on B. As a person, each has the hidden titles of both."""
        await fill(live)
        await live.execute("INSERT INTO review_hidden VALUES ('ann', 'Movie', '10', 'Alien', 1990), "
                           "('ben', 'Movie', '10', 'Heat', 1990), ('ann', 'Movie', 's7-5', 'Up', 2009), "
                           "('ben', 'Movie', 's7-5', 'Up', 2009), ('ann', 'Episode', '12', 'Dark', 0), "
                           "('ben', 'Episode', '', 'Pluto', 0), ('ben', 'Movie', '99', 'Gone', 2000)")
        await live.commit()
        server = await returning.give_prefix(moved, [])
        prefix = {first: "", moved: server.id_prefix}
        ann, ben = prefix["A"] + "ann", prefix["B"] + "ben"
        assert set(await rows(live, "SELECT user_id, item_id, title FROM review_hidden")) == {
            *((user, prefix["A"] + "10", "Heat") for user in (ann, ben)),
            *((user, prefix["B"] + "10", "Alien") for user in (ann, ben)),
            *((user, "s7-5", "Up") for user in (ann, ben)),
            (ann, prefix["B"] + "12", "Dark"), (ben, "", "Pluto"), (ben, prefix["B"] + "99", "Gone")}

    async def test_a_title_hidden_on_both_servers_stays_hidden_on_both(self, live, returning):  # noqa: F811
        await fill(live)
        await live.execute("UPDATE history SET item_name = 'Heat' WHERE item_type = 'Movie'")
        await live.execute("UPDATE review_hidden SET title = 'Heat'")
        await live.commit()
        await returning.give_prefix("B", [])
        found = set(await rows(live, "SELECT user_id, item_id FROM review_hidden"))
        assert {("ann", "10"), ("s2-ben", "s2-10")} <= found

    async def test_first_server_keeps_its_ids(self, live, returning, tmp_path):  # noqa: F811
        await fill(live)
        for others in (OtherServers(), OtherServers(frozenset("B")), OtherServers(is_complete=False)):
            assert (await servers_db.recognise(
                live, "A", answers("ann"), give_prefix=returning.give_prefix, others=others)).id_prefix == ""
        assert backups(tmp_path) == []

    async def test_first_server_changes_its_ids_if_another_already_uses_them(self, live, returning):  # noqa: F811
        """The other one was recognised while this one had a new, still unknown ID."""
        await fill(live)
        assert (await servers_db.recognise(
            live, "A", answers("ann"), others=OtherServers(frozenset("B"), frozenset("B")),
            give_prefix=returning.give_prefix)).id_prefix == "s1-"

    async def test_only_server_without_prefix_keeps_its_ids_as_a_further_one(self, live, returning, tmp_path):  # noqa: F811
        """The other one from before is not connected, as when only its address was replaced."""
        await fill(live)
        assert (await servers_db.recognise(
            live, "B", answers("ben"), others=OtherServers(frozenset("N")), is_first=False,
            give_prefix=returning.give_prefix)).id_prefix == ""
        assert backups(tmp_path) == []

    async def test_changes_its_ids_also_while_the_first_server_is_down(self, live, returning):  # noqa: F811
        await fill(live)
        assert (await servers_db.recognise(
            live, "B", answers("ben"), is_first=False, others=OtherServers(is_complete=False),
            give_prefix=returning.give_prefix)).id_prefix == "s2-"

    async def test_nothing_changes_without_a_backup(self, live, returning, monkeypatch):  # noqa: F811
        await fill(live)

        def full_disk(*args):
            raise OSError("full")

        monkeypatch.setattr("empulse.safe_write.create_backup", full_disk)
        with pytest.raises(ChangeError):
            await servers_db.recognise(
                live, "B", answers("ben"), others=OtherServers(frozenset("A")), is_first=False, give_prefix=returning.give_prefix)
        assert await rows(live, "SELECT id_prefix FROM servers") == [("",), ("",)]
        assert await rows(live, "SELECT DISTINCT user_id FROM history") == [("ann",), ("ben",)]

    async def test_waits_for_a_running_play(self, live, returning, sessions):  # noqa: F811
        await fill(live)
        sessions.update_session("s", {"user_id": "ben"})
        with pytest.raises(ChangeError, match="Still streaming"):
            await returning.give_prefix("B", [])
        assert await rows(live, "SELECT id_prefix FROM servers") == [("",), ("",)]


async def test_clone_waits_until_the_server_it_could_be_has_answered(db):
    """Its users alone do not tell whether the unreachable one was installed anew or copied."""
    await servers_db.recognise(db, "A", answers("ann"))
    await add_user(db, "ann", "A")
    with pytest.raises(UnknownServerError, match="other"):
        await servers_db.recognise(db, "B", answers("ann"), others=OtherServers(is_complete=False))
    assert await rows(db, "SELECT emby_id FROM servers") == [("A",)]
    assert (await servers_db.recognise(db, "B", answers("ann"), others=OtherServers(frozenset("A")))).id_prefix == "s2-"


async def test_columns_are_added_to_a_table_from_before(live):  # noqa: F811
    await live.execute("DROP TABLE servers")
    await live.execute("CREATE TABLE servers (id INTEGER PRIMARY KEY, emby_id TEXT UNIQUE NOT NULL, id_prefix TEXT NOT NULL)")
    await live.execute("ALTER TABLE users DROP COLUMN was_removed")
    for _ in range(2):
        await database._migrate(live)
    assert await rows(live, "SELECT name, version, address FROM servers") == []
    assert await rows(live, "SELECT was_removed FROM users") == []
