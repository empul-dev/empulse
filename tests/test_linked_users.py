"""Users an admin has linked to one person: what counts once, what comes back when they are unlinked."""

from datetime import date

import pytest

from empulse.db import history as history_db, review as review_db, stats as stats_db, users as users_db
from empulse.i18n import message_of, set_language, t
from empulse.linked_users import LinkedUsers
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.safe_write import ChangeError
from tests.test_play_time_repair import live, sessions  # noqa: F401

JANUARY = Period(31, "UTC", date(2026, 1, 31))
SHOW = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show", "season_number": 1, "episode_number": 1}


@pytest.fixture
def linked(live, sessions, tmp_path):  # noqa: F811
    return LinkedUsers(tmp_path / "empulse.db", "secret", sessions)


async def add_play(db, user, day, item_id="m1", server=1, **fields):
    return await history_db.insert_history_returning_id(db, {
        "session_key": "k", "user_id": user, "user_name": user.split("-")[-1].title(), "item_id": item_id,
        "item_name": "Film", "item_type": "Movie", "year": 2020, "duration_seconds": 3600, "server_id": server,
        "play_method": "DirectPlay", "started_at": f"2026-01-{day:02d}T20:00:00+00:00",
        "stopped_at": f"2026-01-{day:02d}T21:00:00+00:00", **fields,
    })


async def fill(db):
    """Ann and Kim on server A, Ben and Zoe on server B."""
    await db.execute("INSERT INTO servers (id, emby_id, id_prefix, name) VALUES (1, 'A', '', 'North'), (2, 'B', 's2-', 'South')")
    for user, name, server in (("ann", "Ann", "A"), ("kim", "Kim", "A"), ("s2-ben", "Ben", "B"), ("s2-zoe", "Zoe", "B")):
        await users_db.upsert_user(db, {
            "emby_user_id": user, "username": name, "is_admin": 0, "thumb_url": None, "last_seen": None,
            "server_id": server, "is_first_server": server == "A"})
    await add_play(db, "ann", 1)
    await add_play(db, "ann", 2, "e1", series_id="s1", **SHOW)
    await add_play(db, "s2-ben", 3, "s2-m1", 2)
    await add_play(db, "s2-ben", 4, "s2-e1", 2, series_id="s2-s1", **SHOW)
    await add_play(db, "kim", 5)
    await add_play(db, "kim", 6)
    await add_play(db, "kim", 7)
    for item_id in ("m1", "s2-m1"):
        await db.execute("INSERT INTO movie_identity VALUES (?, 'Film', 2020, 'tmdb:5', ?, 'emby', '', 1)", [item_id, item_id])
    await db.commit()


async def everything(db):
    """What the pages show about users."""
    found = {}
    for scope in (EVERYONE, PlayScope(server=1), PlayScope(server=2)):
        found[scope.server] = [
            await users_db.get_all_users(db, scope),
            await stats_db.get_top_users(db, scope, JANUARY),
            await stats_db.get_top_users_with_stream_type(db, scope, JANUARY),
            await stats_db.get_library_top_users(db, scope, "Movie", JANUARY),
            await stats_db.get_library_stats(db, scope, "Movie"),
            await stats_db.get_library_top_items(db, scope, "Movie", JANUARY),
            await stats_db.get_library_top_items(db, scope, "Episode", JANUARY),
            await stats_db.get_item_user_stats(db, scope, "m1"),
            await stats_db.get_series_user_stats(db, scope, "Show"),
            await stats_db.get_most_watched_movies(db, scope, JANUARY),
            await stats_db.get_most_popular_movies(db, scope, JANUARY),
            await stats_db.get_most_watched_shows(db, scope, JANUARY),
            await stats_db.get_most_popular_shows(db, scope, JANUARY),
            await stats_db.get_period_comparison(db, scope, JANUARY),
        ]
    for user in ("ann", "s2-ben"):
        found[user] = [
            await users_db.get_person(db, user),
            await stats_db.get_user_stats(db, user),
            await stats_db.get_user_plays_per_day(db, user, JANUARY),
            await stats_db.get_user_plays_by_type(db, user, JANUARY),
            await stats_db.get_user_most_watched(db, EVERYONE, user, JANUARY),
            await history_db.get_history_for_user(db, user),
            await review_db.get_year_review(db, EVERYONE, user, 2026),
        ]
    found["reviews"] = await review_db.get_review_users(db, 2026)
    return found


async def tables(db):
    return {
        table: [tuple(r) for r in await db.execute_fetchall(f"SELECT * FROM {table} ORDER BY 1, 2, 3, 4")]
        for table in ("users", "history", "review_hidden")
    }


def ranking(rows):
    return [(r["user_id"], r["user_name"], r["plays"]) for r in rows]


async def test_a_person_counts_once(live, linked):  # noqa: F811
    await fill(live)
    await linked.link(["s2-ben", "ann"])
    assert ranking(await stats_db.get_top_users(live, EVERYONE, JANUARY)) == [("ann", "Ann", 4), ("kim", "Kim", 3)]
    assert ranking(await stats_db.get_library_top_users(live, EVERYONE, "Movie", JANUARY)) == [("kim", "Kim", 3), ("ann", "Ann", 2)]
    assert ranking(await stats_db.get_item_user_stats(live, EVERYONE, "m1")) == [("kim", "Kim", 3), ("ann", "Ann", 2)]
    assert ranking(await stats_db.get_series_user_stats(live, EVERYONE, "Show")) == [("ann", "Ann", 2)]
    assert ranking(await stats_db.get_top_users_with_stream_type(live, EVERYONE, JANUARY)) == [("ann", "Ann", 4), ("kim", "Kim", 3)]
    for query in (stats_db.get_most_watched_movies, stats_db.get_most_popular_movies):
        assert [m["users"] for m in await query(live, EVERYONE, JANUARY)] == [2]
    for query in (stats_db.get_most_watched_shows, stats_db.get_most_popular_shows):
        assert [s["users"] for s in await query(live, EVERYONE, JANUARY)] == [1]
    assert (await stats_db.get_library_stats(live, EVERYONE, "Movie"))["all_time"]["users"] == 2
    for item_type, users in (("Movie", 2), ("Episode", 1)):
        assert [i["users"] for i in await stats_db.get_library_top_items(live, EVERYONE, item_type, JANUARY)] == [users]
    assert (await stats_db.get_period_comparison(live, EVERYONE, JANUARY))["current"]["unique_users"] == 2


async def test_a_chosen_server_narrows_a_person(live, linked):  # noqa: F811
    await fill(live)
    await linked.link(["ann", "s2-ben"])
    south = PlayScope(server=2)
    assert ranking(await stats_db.get_top_users(live, south, JANUARY)) == [("ann", "Ann", 2)]
    users = await users_db.get_all_users(live, south)
    assert [(u["emby_user_id"], u["username"], u["total_plays"]) for u in users] == [("ann", "Ann", 2), ("s2-zoe", "Zoe", 0)]
    assert [m["emby_user_id"] for m in users[0]["users"]] == ["s2-ben"]


@pytest.mark.parametrize("user", ["ann", "s2-ben"])
async def test_every_user_of_a_person_has_the_same_page(live, linked, user):  # noqa: F811
    await fill(live)
    await linked.link(["ann", "s2-ben"])
    person = await users_db.get_person(live, user)
    assert (person["emby_user_id"], person["username"], person["total_plays"]) == ("ann", "Ann", 4)
    assert (await stats_db.get_user_stats(live, user))["total_plays"] == 4
    assert sum(d["plays"] for d in await stats_db.get_user_plays_per_day(live, user, JANUARY)) == 4
    assert {t["item_type"]: t["plays"] for t in await stats_db.get_user_plays_by_type(live, user, JANUARY)} == {"Movie": 2, "Episode": 2}
    assert {w["title"]: w["plays"] for w in await stats_db.get_user_most_watched(live, EVERYONE, user, JANUARY)} == {"Film": 2, "Show": 2}
    assert [h["user_id"] for h in await history_db.get_history_for_user(live, user)] == ["s2-ben", "s2-ben", "ann", "ann"]
    review = await review_db.get_year_review(live, EVERYONE, user, 2026)
    assert (review["seconds"], review["episodes"], review["movie_count"], review["days_active"]) == (4 * 3600, 1, 1, 4)
    assert [(u["user_id"], u["username"], u["seconds"]) for u in await review_db.get_review_users(live, 2026)] == [
        ("ann", "Ann", 4 * 3600), ("kim", "Kim", 3 * 3600)]


async def test_user_list_has_one_row_per_person(live, linked):  # noqa: F811
    await fill(live)
    await live.execute("UPDATE users SET last_seen = '2026-01-04T10:00:00+00:00' WHERE emby_user_id = 'ann'")
    await live.execute("UPDATE users SET last_seen = '2026-01-04 11:00:00' WHERE emby_user_id = 's2-ben'")
    await live.commit()
    await linked.link(["ann", "s2-ben"])

    async def names(**sorting):
        return [u["username"] for u in await users_db.get_all_users(live, EVERYONE, **sorting)]

    assert await names() == await names(sort_by="duration") == ["Ann", "Kim", "Zoe"]
    assert await names(sort_by="user", sort_order="desc") == ["Zoe", "Kim", "Ann"]
    [ann, *_] = await users_db.get_all_users(live, EVERYONE, "last_seen")
    assert ann["last_seen"] == "2026-01-04 11:00:00"
    assert [(u["emby_user_id"], u["username"], u["total_plays"]) for u in ann["users"]] == [("ann", "Ann", 2), ("s2-ben", "Ben", 2)]


async def test_unlinking_restores_the_state_before_exactly(live, linked):  # noqa: F811
    await fill(live)
    await review_db.hide_title(live, "s2-ben", 3)
    before = await tables(live), await everything(live)
    await linked.link(["ann", "s2-ben", "s2-zoe"])
    assert await everything(live) != before[1]
    owners = [r[0] for r in await live.execute_fetchall("SELECT user_id FROM history ORDER BY id")]
    assert owners == ["ann", "ann", "s2-ben", "s2-ben", "kim", "kim", "kim"]
    await linked.unlink("s2-zoe")
    assert (await tables(live), await everything(live)) == before


async def test_plays_recorded_while_linked_stay_with_their_user(live, linked):  # noqa: F811
    await fill(live)
    await linked.link(["ann", "s2-ben"])
    await add_play(live, "s2-ben", 8, "s2-m9", 2)
    assert ranking(await stats_db.get_top_users(live, EVERYONE, JANUARY))[0] == ("ann", "Ann", 5)
    await linked.unlink("ann")
    assert ranking(await stats_db.get_top_users(live, EVERYONE, JANUARY)) == [("kim", "Kim", 3), ("s2-ben", "Ben", 3), ("ann", "Ann", 2)]


@pytest.mark.parametrize("users", [[], ["ann"], ["ann", "ann"], ["ann", "nobody"], ["kim", "s2-ben"]])
async def test_link_needs_two_users_who_are_not_linked(live, linked, users):  # noqa: F811
    await fill(live)
    await linked.link(["s2-ben", "s2-zoe"])
    before = await tables(live)
    with pytest.raises(ChangeError):
        await linked.link(users)
    assert await tables(live) == before


@pytest.mark.parametrize("users, reason", [
    (["ann"], "Wähle mindestens zwei Benutzer aus."), (["ann", "nobody"], "Einen dieser Benutzer gibt es nicht mehr."),
    (["kim", "s2-ben"], "Einer dieser Benutzer ist schon verknüpft."),
])
async def test_why_users_cannot_be_linked_in_german(live, linked, users, reason):  # noqa: F811
    await fill(live)
    await linked.link(["s2-ben", "s2-zoe"])
    with pytest.raises(ChangeError) as error:
        await linked.link(users)
    set_language("de")
    try:
        assert t(message_of(error.value)) == reason
    finally:
        set_language("en")


async def test_link_and_unlink_again_after_an_earlier_version_recorded_plays(live, linked):  # noqa: F811
    """It knows nothing of persons, so its plays have none until the next start."""
    from empulse import database

    await fill(live)
    await linked.link(["ann", "s2-ben"])
    await live.execute("INSERT INTO history (session_key, user_id, started_at, stopped_at, duration_seconds)"
                       " VALUES ('k', 's2-ben', '2026-01-09', '2026-01-09', 3600)")
    await live.commit()
    await database.init_db()
    assert ranking(await stats_db.get_top_users(database.get_db(), EVERYONE, JANUARY))[0] == ("ann", "Ann", 5)


@pytest.mark.parametrize("others, person", [(["s2-ben"], None), (["s2-ben", "s2-zoe"], "s2-ben")])
async def test_start_repairs_a_person_whose_main_user_an_earlier_version_deleted(live, linked, others, person):  # noqa: F811
    from empulse import database

    await fill(live)
    await linked.link(["ann", *others])
    await live.execute("DELETE FROM users WHERE emby_user_id = 'ann'")
    await live.execute("DELETE FROM history WHERE user_id = 'ann'")
    await live.commit()
    await database.init_db()
    db = database.get_db()
    for table, column in (("users", "emby_user_id"), ("history", "user_id")):
        rows = await db.execute_fetchall(f"SELECT DISTINCT person_id FROM {table} WHERE {column} LIKE 's2-%'")
        assert [row[0] for row in rows] == [person]
    assert ranking(await stats_db.get_top_users(db, EVERYONE, JANUARY))[1] == ("s2-ben", "Ben", 2)


def on_server(server, *names):
    from empulse.emby.models import EmbyUser
    return [EmbyUser(Id=name, Name=name, ServerId=server) for name in names]


@pytest.mark.parametrize("others", [["s2-ben"], ["s2-ben", "s2-zoe"]])
async def test_deleting_a_removed_user_leaves_the_others_of_the_person(live, linked, sessions, tmp_path, others):  # noqa: F811
    """Ann is the main user, so another one takes that place, or the last one is not linked any more."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from empulse.removed_users import RemovedUsers

    await fill(live)
    await linked.link(["ann", *others])
    await review_db.hide_title(live, "ann", 1)
    emby = SimpleNamespace(
        get_users=AsyncMock(return_value=on_server("A", "kim")), server_id="A", may_be_copy=lambda: False)
    before = await tables(live)
    await RemovedUsers(tmp_path / "empulse.db", "secret", sessions, emby, client_of=lambda _: emby).delete("ann")

    after = await tables(live)
    assert len(before["history"]) - len(after["history"]) == 2
    assert ranking(await stats_db.get_top_users(live, EVERYONE, JANUARY)) == [("kim", "Kim", 3), ("s2-ben", "Ben", 2)]
    assert await users_db.get_person(live, "ann") is None
    ben = await users_db.get_person(live, "s2-ben")
    assert (ben["username"], ben["total_plays"], [u["emby_user_id"] for u in ben["users"]]) == ("Ben", 2, others)
    [[person]] = await live.execute_fetchall("SELECT person_id FROM users WHERE emby_user_id = 's2-ben'")
    assert person == (None if len(others) == 1 else "s2-ben")
    # The title was hidden for the person, so it stays hidden
    review = await review_db.get_year_review(live, EVERYONE, "s2-ben", 2026)
    assert (review["movies"], len(review["hidden"])) == ([], 1)


async def test_a_link_survives_new_ids_of_its_users(live, linked, sessions, tmp_path):  # noqa: F811
    """The server of the main user gets a prefix, see returning_server.py."""
    from empulse.returning_server import ReturningServer

    await fill(live)
    await linked.link(["ann", "s2-ben"])
    server = await ReturningServer(tmp_path / "empulse.db", "secret", sessions).give_prefix("A", [])
    new = f"{server.id_prefix}ann"
    assert ranking(await stats_db.get_top_users(live, EVERYONE, JANUARY)) == [(new, "Ann", 4), (f"{server.id_prefix}kim", "Kim", 3)]
    assert [u["emby_user_id"] for u in (await users_db.get_person(live, "s2-ben"))["users"]] == [new, "s2-ben"]
    await linked.unlink(new)
    assert (await stats_db.get_user_stats(live, new))["total_plays"] == 2


async def test_posters_of_series_are_ones_the_viewer_may_open(live, linked):  # noqa: F811
    await fill(live)
    await add_play(live, "ann", 9, "e1", series_id="s1", **SHOW)  # the latest one
    await linked.link(["ann", "s2-ben"])
    ben = PlayScope(("ann", "s2-ben"), gone_ids=("ann",))
    for scope, poster in ((ben, "s2-s1"), (EVERYONE, "s1")):
        for found in (
            await stats_db.get_most_watched_shows(live, scope, JANUARY),
            await stats_db.get_library_top_items(live, scope, "Episode", JANUARY),
            await stats_db.get_user_most_watched(live, scope, "s2-ben", JANUARY),
        ):
            assert [row["poster_id"] for row in found if "Show" in row.values()] == [poster]
