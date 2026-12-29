"""What a linked user may see, and no longer once unlinked, on a running Empulse."""

import asyncio
import re
from datetime import timedelta
from itertools import product

import pytest

from empulse.database import get_db
from empulse.db import persons as persons_db, review as review_db, servers as servers_db, users as users_db
from empulse.web.rate_limit import api_limiter
from tests import test_own_data_only as own_data
from tests.test_access_per_server import PUBLIC, SECRETS, Socket, libraries_synced, two  # noqa: F401
from tests.test_choose_server import SELECTOR, choices, choose
from tests.test_login_per_server import another_browser, embys, enable, sign_in  # noqa: F401
from tests.test_same_title import add_play, add_plays, identified
from tests.test_server_outages import cinemas, start, streaming, synced, until  # noqa: F401

SHOW = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show"}


async def link(admin, *user_ids):
    answer = await admin.post("/api/linked-users", data={"user_ids": list(user_ids)})
    assert answer.status_code == 200 and 'class="error"' not in answer.text


async def unlink(admin, user_id):
    assert (await admin.delete(f"/api/linked-users/{user_id}")).status_code == 200


@pytest.fixture
def ask_all(monkeypatch):
    """Every answer to a GET request, without what changes each time."""
    monkeypatch.setattr(api_limiter, "limit", 100_000)
    for name, values in {
        "user_id": ["ann", "s2-ben", "sam", "s2-sam"], "item_id": ["42", "60", "70", "s2-43", "s2-61", "s2-71"],
        "history_id": [str(n) for n in range(1, 9)], "session_key": ["ann_d_42"], "play_id": ["1", "5"],
    }.items():
        monkeypatch.setitem(own_data.PATH_VALUES, name, values)
    monkeypatch.setitem(own_data.QUERY_VALUES, "library_id", [None, "3", "s2-3"])
    monkeypatch.setitem(own_data.QUERY_VALUES, "user_id", [None, "ann", "s2-ben", "sam"])
    monkeypatch.setitem(own_data.QUERY_VALUES, "name", [None, "Show"])

    async def ask_all(browser, app):
        answers = {}
        for url in own_data.urls(app):
            if not url.startswith((*PUBLIC, "/login", "/logout")):
                answer = await browser.get(url)
                answers[url] = answer.status_code, re.sub(r'nonce="[^"]*"', "", answer.text)
        return answers
    return ask_all


async def assign_plays():
    """As after every sync of the users."""
    await servers_db.assign_plays(get_db())
    await get_db().commit()


async def add_plays_of_sam():
    """Four plays of Ann and Ben, then two of Sam on North and two on South."""
    await add_plays()
    await add_play("42", "sam", 5, duration_seconds=1200)
    await add_play("70", "sam", 6, series_id="60", duration_seconds=1200, **SHOW)
    await add_play("s2-43", "s2-sam", 7, duration_seconds=1200)
    await add_play("s2-71", "s2-sam", 8, series_id="s2-61", duration_seconds=1200, **SHOW)
    await assign_plays()


async def test_a_linked_user_sees_both_servers_on_every_route_until_unlinked(two, ask_all):  # noqa: F811
    async with two() as (admin, _), another_browser(admin.app) as sam:
        await synced("sam", "s2-sam")
        await enable(admin, "s2-sam")
        assert await sign_in(sam, "sam", "South-sam") == "/"
        await identified("42", "s2-43")
        await libraries_synced()
        await add_plays_of_sam()
        for_admin = await ask_all(admin, admin.app)  # fills every cache
        before = await ask_all(sam, admin.app)

        await link(admin, "sam", "s2-sam")
        linked = await ask_all(sam, admin.app)
        others = r"\b[Aa]nn\b", r"\b[Bb]en\b"
        for url, (status, text) in linked.items():
            assert status < 500, url
            found = [name for name in others if re.search(name, text) and not re.search(name, url)]
            assert not found, f"{url} names {found}"
        refused = {url for url, (status, _) in linked.items() if status == 403}
        assert all(url in refused for url in ("/users", "/settings", "/users/ann", "/users/s2-ben", "/api/linked-users",
                                              "/api/history-detail/1", "/api/history-detail/3", "/api/img/user/ann"))
        assert not [url for url in refused if re.search(r"(/item/|/img/)(42|60|70)\b", url)]
        everything = " ".join(text for _, text in linked.values())
        assert all(re.search(secret, everything) for secret in SECRETS["North"] + SECRETS["South"]
                   if secret not in others and "Film " not in secret)
        assert len(linked["/api/export/history"][1].splitlines()) == 1 + 4
        assert linked["/users/sam"] == linked["/users/s2-sam"] and linked["/users/sam"][0] == 200
        for url in ("/api/history-detail/5", "/api/history-detail/7", "/api/img/user/sam", "/api/img/user/s2-sam",
                    f"/users/sam/review?year={own_data.NOW.year}", "/api/charts/user/sam/daily-plays?days=30"):
            assert linked[url][0] == 200, url
        assert await ask_all(sam, admin.app) == linked

        await unlink(admin, "sam")
        after = await ask_all(sam, admin.app)
        assert {url for url in before if after[url] != before[url]} == set()
        admin_after = await ask_all(admin, admin.app)
        assert {url for url in for_admin if admin_after[url] != for_admin[url]} <= {"/api/backup"}  # the file itself


async def test_a_linked_user_can_change_nothing_but_the_chosen_server_and_the_display_choice(two, ask_all):  # noqa: F811
    async with two() as (admin, ben):
        await link(admin, "ann", "s2-ben")
        for route in own_data.api_routes(admin.app):
            for method, path in product(route.methods - {"GET", "HEAD"}, own_data.paths(route)):
                if path not in ("/login", "/logout", "/api/chosen-server", "/api/display-choice"):
                    assert (await ben.request(method, path)).status_code == 403, f"{method} {path}"


async def test_a_linked_user_can_choose_between_their_servers(two):  # noqa: F811
    async with two() as (admin, ben):
        await add_plays()
        await assign_plays()
        assert (await ben.put("/api/chosen-server")).status_code == 403
        await link(admin, "ann", "s2-ben")
        assert list(choices((await ben.get("/")).text)) == ["All servers", "Cinema North", "Cinema South"]

        async def users():
            rows = (await ben.get("/api/export/history?format=json")).json()
            return {row["user_name"] for row in rows}

        assert await users() == {"ann", "s2-ben"}
        await choose(ben, "Cinema North")
        assert await users() == {"ann"}
        await unlink(admin, "ann")  # the cookie stays
        assert await users() == {"s2-ben"}
        assert not SELECTOR.search((await ben.get("/")).text)
        assert (await ben.put("/api/chosen-server?server=1")).status_code == 403


async def test_streams_on_two_servers_at_once_are_both_shown(embys, two):  # noqa: F811
    for emby in embys.values():
        emby.is_playing = True
    async with two() as (admin, ben):
        await streaming(admin, "Film North", "Film South")
        assert "Film North" not in (await ben.get("/api/now-playing")).text
        await link(admin, "ann", "s2-ben")
        for browser in (admin, ben):
            page = (await browser.get("/api/now-playing")).text
            assert page.count('class="now-playing-card"') == 2 and "Film North" in page and "Film South" in page
            assert (await browser.get("/api/export/history?format=json")).json().__len__() == 2
            for name, other in (("North", "South"), ("South", "North")):
                await choose(browser, f"Cinema {name}")
                page = (await browser.get("/api/now-playing")).text
                assert f"Film {name}" in page and f"Film {other}" not in page
            await choose(browser, "All servers")
        [row] = await get_db().execute_fetchall("SELECT COUNT(*), COUNT(DISTINCT user_id), COUNT(DISTINCT person_id) FROM history")
        assert tuple(row) == (2, 2, 1)
        await unlink(admin, "ann")
        assert "Film North" not in (await ben.get("/api/now-playing")).text


async def test_open_browsers_follow_the_link_at_once(embys, two):  # noqa: F811
    """The WebSocket stays connected while the admin links and unlinks."""
    from empulse.web.websocket import websocket_endpoint

    async with two() as (admin, ben), asyncio.TaskGroup() as tasks:
        socket = Socket(ben)
        tasks.create_task(websocket_endpoint(socket))
        await socket.is_open.wait()
        embys["South"].is_down = True

        async def is_noticed():
            return admin.app.state.connections.clients[1].problem is not None
        await until(is_noticed)

        async def told():
            return bool(socket.received)
        await link(admin, "ann", "s2-ben")
        await until(told)  # about North
        await unlink(admin, "ann")
        await asyncio.sleep(0.05)  # a message that was under way
        socket.received.clear()
        await asyncio.sleep(0.2)  # ten polls
        assert socket.received == []
        socket.is_closed.set()


async def test_a_server_without_a_link_stays_closed(embys, two):  # noqa: F811
    async with two() as (admin, ben):
        assert (await ben.get("/item/42")).status_code == 403
        await link(admin, "ann", "s2-ben")
        embys["North"].is_down = True
        assert (await ben.get("/item/42")).status_code == 200  # may see it, whether it is up or not
        await unlink(admin, "s2-ben")
        assert (await ben.get("/item/42")).status_code == 403


async def test_history_filter_covers_the_person(two):  # noqa: F811
    async with two() as (admin, _):
        await add_plays()
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        page = (await admin.get("/history")).text.partition("</main>")[0]
        assert re.findall(r'<option value="([a-z][^"]*)">([^<]+)</option>', page) == [
            ("ann", "Ann · Cinema North, Cinema South"), ("sam", "Sam · Cinema North"), ("s2-sam", "Sam · Cinema South")]
        for user_id in ("ann", "s2-ben"):
            assert len((await admin.get(f"/api/export/history?format=json&user_id={user_id}")).json()) == 4
            assert "s2-ben" in (table := (await admin.get(f"/api/history-table?user_id={user_id}")).text) and ">ann<" in table
        await choose(admin, "Cinema South")
        assert len((await admin.get("/api/export/history?format=json&user_id=ann")).json()) == 2


async def test_review_and_its_hidden_titles_cover_the_person(two):  # noqa: F811
    async with two() as (admin, ben):
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        await add_plays()

        async def review(browser, user_id):
            return (await browser.get(f"/api/users/{user_id}/review?year=2026")).json()

        def titles(found):
            return {t["title"] for t in found["movie_wall"] + found["series"]}

        await link(admin, "ann", "s2-ben")
        assert await review(admin, "ann") == await review(admin, "s2-ben")
        found = await review(ben, "s2-ben")
        assert (found["username"], found["server_name"], found["seconds"]) == ("Ann", "Cinema North & Cinema South", 4 * 3600)
        assert titles(found) == {"Film", "Show"}
        assert (await admin.put("/api/users/ann/review/hidden/1")).status_code == 204  # a play on North
        assert titles(await review(ben, "s2-ben")) == {"Show"}
        await unlink(admin, "ann")
        assert titles(await review(admin, "ann")) == titles(await review(ben, "s2-ben")) == {"Show"}
        await link(admin, "ann", "s2-ben")
        assert (await admin.delete("/api/users/ann/review/hidden/2")).status_code == 204  # the one on South
        await unlink(admin, "ann")
        assert titles(await review(admin, "ann")) == titles(await review(ben, "s2-ben")) == {"Film", "Show"}


async def test_settings_suggest_equal_names_and_link_nobody_on_their_own(two):  # noqa: F811
    async with two() as (admin, _):
        await synced("ann", "sam", "s2-ben", "s2-sam")
        assert 'hx-get="/api/linked-users"' in (await admin.get("/settings")).text
        page = (await admin.get("/api/linked-users")).text
        assert page.count('class="linked-suggestion"') == 1 and "Unlink" not in page
        assert [tuple(r) for r in await get_db().execute_fetchall("SELECT 1 FROM users WHERE person_id IS NOT NULL")] == []
        await link(admin, "sam", "s2-sam")
        page = (await admin.get("/api/linked-users")).text
        assert 'class="linked-suggestion"' not in page and page.count("Unlink") == 1
        assert 'value="sam"' not in page and 'value="ann"' in page
        answer = await admin.post("/api/linked-users", data={"user_ids": ["ann"]})
        assert "Select at least two users." in answer.text


async def test_users_page_keeps_a_login_for_each_user(two):  # noqa: F811
    async with two() as (admin, _):
        await synced("sam", "s2-sam")
        await link(admin, "sam", "s2-sam")
        page = (await admin.get("/users")).text
        assert page.count('<a href="/users/sam">Sam</a>') == 1 and '"/users/s2-sam"' not in page
        assert re.findall(r'class="toggle-enabled \w+"\s+data-user-id="([^"]+)"', page).count("sam") == 1
        assert 'data-user-id="s2-sam"' in page


async def test_login_belongs_to_the_user_on_the_chosen_server(two):  # noqa: F811
    async with two() as (admin, _):
        await synced("sam", "s2-sam")
        await link(admin, "sam", "s2-sam")
        await choose(admin, "Cinema South")
        page = (await admin.get("/users")).text
        assert '<a href="/users/sam">' in page
        assert 'data-user-id="s2-sam"' in page and 'data-user-id="sam"' not in page


async def test_a_missing_user_opens_no_server_while_another_one_is_down(embys, start):  # noqa: F811
    """North could be a copy of West, so Sam is only taken for missing until West has answered."""
    embys["West"].is_down = True
    async with start("North", "South", "West") as admin, another_browser(admin.app) as ben:
        await synced("sam", "s2-ben")
        await enable(admin, "s2-ben")
        assert await sign_in(ben, "ben", "South-ben") == "/"
        await link(admin, "sam", "s2-ben")
        assert (await ben.get("/item/42")).status_code == 200
        north = admin.app.state.connections.clients[0]
        everyone = await north.get_users()

        async def sync(users):
            assert north.may_be_copy()
            await users_db.mark_and_log_out_removed_users(
                get_db(), users, pinned_server=north.server_id, may_be_copy=north.may_be_copy())
        await sync([user for user in everyone if user.id != "sam"])
        assert (await users_db.get_user(get_db(), "sam"))["presence"] == "present"
        assert (await ben.get("/item/42")).status_code == 403
        assert "from North" not in (await ben.get("/api/recently-added")).text
        await sync(everyone)
        assert (await ben.get("/item/42")).status_code == 200


async def test_titles_of_a_closed_server_have_no_link(two):  # noqa: F811
    async with two() as (admin, ben):
        await add_plays()
        await add_play("70", "ann", 9, series_id="60", **SHOW)  # the latest one
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        play = "/api/history-detail/1"  # of Ann
        pages = "/users/s2-ben", "/api/stats-cards", "/api/history-table", play
        ids = r'(?:/item/|/api/img/)(?!user/)([\w-]+)'

        async def linked(browser):
            return {i for page in pages for i in re.findall(ids, (await browser.get(page)).text)}
        assert {"42", "60"} <= await linked(ben)
        await get_db().execute("UPDATE users SET presence = 'removed' WHERE emby_user_id = 'ann'")
        await get_db().commit()
        found = await linked(ben)
        assert {"s2-43", "s2-61"} <= found and all(i.startswith("s2-") for i in found)
        assert "Film" in (await ben.get(play)).text
        assert {"42", "60"} <= await linked(admin)
        # The series was played last on North, but its poster comes from where Ben may open it
        review = (await ben.get("/api/users/s2-ben/review?year=2026")).json()
        assert {s["poster_id"] for s in review["series"]} == {"s2-61"}


async def remove(user_id):
    await get_db().execute("UPDATE users SET presence = 'removed' WHERE emby_user_id = ?", [user_id])
    await get_db().commit()


@pytest.mark.parametrize("item_id, is_there", [("s2-61", False), ("s2-999", False), ("s2-999", True)])
async def test_series_page_does_not_lead_to_a_closed_server(embys, two, item_id, is_there):  # noqa: F811
    async with two() as (admin, ben):
        await add_plays()
        await add_play("70", "ann", 9, series_id="60", **SHOW)  # the latest one
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        await remove("ann")
        if not is_there:
            embys["South"].items = [item for item in embys["South"].items if item["Id"] != "61"]
        page = await ben.get(f"/item/{item_id}?type=series&name=Show")
        assert page.status_code == 200 and "Show" in page.text and "from North" not in page.text
        assert ("from South" in page.text) == is_there
        assert all(i.startswith("s2-") for i in re.findall(r"/api/img/(?:backdrop/)?([\w-]+)", page.text))


async def test_no_broken_posters_of_a_closed_server(two):  # noqa: F811
    async with two() as (admin, ben):
        for days, (item_id, user, fields) in enumerate((
            ("77", "ann", {"item_name": "Only there"}), ("70", "ann", {"series_id": "60", **SHOW}),
            ("s2-71", "s2-ben", {"series_id": "s2-61", **SHOW}),
        ), 1):
            at = (own_data.NOW - timedelta(days=days)).isoformat()
            await add_play(item_id, user, 1, **fields, started_at=at, stopped_at=at)
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        await remove("ann")
        cards = (await ben.get("/api/stats-cards")).text
        assert "Only there" in cards and "<img  " not in cards and 'src=""' not in cards
        for page in ("/libraries/Movie", "/libraries/Episode", "/api/stats-cards", "/users/s2-ben"):
            text = (await ben.get(page)).text
            assert "Only there" in text or "Show" in text, page
            assert set(re.findall(r"/api/img/(?!user/)([\w-]+)", text)) <= {"s2-61", "s2-71"}, page
        year = (own_data.NOW - timedelta(days=3)).year  # of the play on South
        assert "s2-61" in str((await ben.get(f"/api/users/s2-ben/review?year={year}")).json()["series"])
        scope = await persons_db.get_person_scope(get_db(), "s2-ben")
        assert await review_db.get_top_posters(get_db(), scope, year) == ["s2-61"]


@pytest.mark.parametrize("gone", ["presence = 'removed'", "presence = 'other_server', was_removed = 1"])
async def test_a_removed_user_opens_no_server_but_keeps_their_plays(two, gone):  # noqa: F811
    async with two() as (admin, ben):
        await libraries_synced()
        await add_plays()
        await assign_plays()
        await link(admin, "ann", "s2-ben")
        assert (await ben.get("/item/42")).status_code == 200
        assert SELECTOR.search((await ben.get("/")).text)
        await get_db().execute(f"UPDATE users SET {gone} WHERE emby_user_id = 'ann'")
        await get_db().commit()
        assert (await ben.get("/item/42")).status_code == 403
        assert (await ben.get("/item/s2-43")).status_code == 200
        assert not SELECTOR.search((await ben.get("/")).text)
        assert len((await ben.get("/api/export/history?format=json")).json()) == 4


async def test_with_one_server_there_is_nothing_to_link(start, embys):  # noqa: F811
    async with start("North") as admin:
        await synced("ann")
        assert "/api/linked-users" not in (await admin.get("/settings")).text
