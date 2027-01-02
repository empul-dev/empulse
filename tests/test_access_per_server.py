"""Someone who is no admin gets nothing of a server they have no user on, on a running Empulse."""

import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from empulse.database import get_db
from empulse.db import libraries as libraries_db, movies as movies_db, review as review_db, stats as stats_db
from empulse.db.movies import MovieIdentity
from empulse.emby import cache as emby_cache
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web.auth import COOKIE_NAME
from empulse.web.rate_limit import api_limiter
from tests import test_own_data_only as own_data
from tests.test_login_per_server import another_browser, embys, enable, sign_in  # noqa: F401
from tests.test_same_title import add_play, add_plays, identified
from tests.test_server_outages import cinemas, start, streaming, synced, until  # noqa: F401

# The login page shows these posters to everyone, before it is known who is there
PUBLIC = ("/api/random-posters", "/api/login-posters/")
# What only one of them has
SECRETS = {
    "North": ["from North", "Film North", "Movies North", "Cinema North", r"\b[Aa]nn\b", r"/42\b", r"/60\b"],
    "South": ["from South", "Film South", "Movies South", "Cinema South", r"\b[Bb]en\b", r"\bs2-"],
}
NORTH_ONLY = "/item/42", "/item/60?type=series&name=Show", "/api/img/42?w=100", "/api/img/42?w=300", "/api/img/backdrop/42"


@pytest.fixture
def two(embys, start):  # noqa: F811
    """Both servers, with an admin and with Ben, who only has a user on South."""
    @asynccontextmanager
    async def two():
        async with start("North", "South") as admin, another_browser(admin.app) as ben:
            await synced("ann", "s2-ben")
            await enable(admin, "s2-ben")
            assert await sign_in(ben, "ben", "South-ben") == "/"
            yield admin, ben
    return two


async def libraries_synced():
    async def condition():
        return len(await get_db().execute_fetchall("SELECT 1 FROM libraries")) == 2
    await until(condition)


@pytest.mark.parametrize("own, other, item", [("South", "North", "s2-43"), ("North", "South", "42")])
async def test_no_route_tells_about_another_server(embys, two, monkeypatch, own, other, item):  # noqa: F811
    monkeypatch.setattr(api_limiter, "limit", 100_000)
    values = {
        "user_id": ["ann", "s2-ben", "sam", "s2-sam"], "item_id": ["42", "60", "70", "s2-43", "s2-61", "s2-71"],
        "history_id": ["1", "2", "3", "4"], "session_key": ["ann_d_42", "s2-ben_d_s2-42"], "play_id": ["1", "2"],
    }
    for name, value in values.items():
        monkeypatch.setitem(own_data.PATH_VALUES, name, value)
    monkeypatch.setitem(own_data.QUERY_VALUES, "library_id", [None, "3", " 3", "s2-3", " s2-3"])
    monkeypatch.setitem(own_data.QUERY_VALUES, "user_id", [None, "ann", "s2-ben"])
    monkeypatch.setitem(own_data.QUERY_VALUES, "name", [None, "Show"])
    for emby in embys.values():
        emby.is_playing = True
    async with two() as (admin, _), another_browser(admin.app) as viewer:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await enable(admin, "s2-sam")
        assert await sign_in(viewer, "sam", f"{own}-sam") == "/"
        await identified("42", "s2-43")
        await libraries_synced()
        await streaming(admin, "Film North", "Film South")
        await add_plays()

        async def ask_all(browser):
            answers = {}
            for url in own_data.urls(admin.app):
                if not url.startswith((*PUBLIC, "/login", "/logout")):
                    answer = await browser.get(url)
                    # The nonce is random, so it can contain "s2-"
                    answers[url] = answer.status_code, re.sub(r'nonce="[^"]*"', "", answer.text)
            return answers

        for_admin = await ask_all(admin)  # fills every cache
        for_viewer = await ask_all(viewer)
        for url, (status, text) in for_viewer.items():
            assert status < 500, url
            found = [secret for secret in SECRETS[other] if re.search(secret, text) and not re.search(secret, url)]
            assert not found and text != other, f"{url} names {found}"
        seen = " ".join(text for _, text in for_admin.values())
        assert all(re.search(secret, seen) for secret in SECRETS[other]), "This test would not notice them"
        assert any(text == other for _, text in for_admin.values())  # an image
        assert f"Film from {own}" in for_viewer[f"/item/{item}"][1] and for_viewer[f"/api/img/{item}"][1] == own
        assert f"/item/{item}" in for_viewer["/api/recently-added"][1]
        assert all(f"Movies {own}" in for_viewer[url][1] for url in ("/libraries", "/unwatched"))


@pytest.mark.parametrize("is_down", [False, True])
async def test_saved_copies_are_refused_too(embys, two, is_down):  # noqa: F811
    async with two() as (admin, ben):
        async def is_on_wall():
            return admin.app.state.poster_cache.get_image("42") is not None
        await until(is_on_wall)
        for url in NORTH_ONLY:
            assert (await admin.get(url)).status_code == 200, url
        embys["North"].is_down = is_down
        for url in NORTH_ONLY:
            answer = await admin.get(url)
            assert answer.status_code == 200 and ("/img/" not in url or answer.text == "North"), url
            answer = await ben.get(url)
            assert answer.status_code == 403 and "North" not in answer.text, url


async def test_server_that_was_taken_out_of_the_config_stays_closed(embys, two, start):  # noqa: F811
    async with two() as (admin, _):
        await libraries_synced()
        for url in NORTH_ONLY:
            await admin.get(url)
        await enable(admin, "s2-sam")
    async with start("South") as admin, another_browser(admin.app) as sam:
        assert await sign_in(sam, "sam", "South-sam") == "/"
        assert (await admin.get("/api/img/backdrop/42")).text == "North"  # the saved copy
        for url in NORTH_ONLY:
            assert (await sam.get(url)).status_code == 403, url
        for browser, is_shown in ((admin, True), (sam, False)):
            assert ("Movies North" in (await browser.get("/libraries")).text) == is_shown
        assert (await sam.get("/item/s2-43")).status_code == 200


async def test_images_are_not_kept_by_a_proxy_in_between(two):
    async with two() as (admin, ben):
        for url in ("/api/img/42", "/api/img/42?w=300", "/api/img/backdrop/42"):
            assert (await admin.get(url)).headers["cache-control"].startswith("private"), url


async def test_library_of_another_server_is_refused(two):
    async with two() as (admin, ben):
        await libraries_synced()
        for path in ("/api/unwatched", "/api/unwatched-table"):
            for library_id in ("3", " 3", "3 "):
                assert (await admin.get(path, params={"library_id": library_id})).status_code == 200
                assert (await ben.get(path, params={"library_id": library_id})).status_code == 403


async def test_title_does_not_open_on_another_server(embys, two):  # noqa: F811
    async with two() as (admin, ben):
        await identified("42", "s2-43")
        await add_plays()
        embys["South"].is_down = True
        for url in ("/item/s2-43", "/item/s2-61?type=series&name=Show"):
            assert "from North" in (await admin.get(url)).text, url
            page = (await ben.get(url)).text
            assert "from North" not in page and "Emby is currently unreachable." in page, url


async def test_year_in_review_names_the_server_of_the_user(two):
    async with two() as (admin, ben):
        await add_play("42", "ann", 1)
        await add_play("s2-43", "s2-ben", 2)

        async def server_name(browser, user_id):
            return (await browser.get(f"/api/users/{user_id}/review?year=2026")).json()["server_name"]

        async def is_named():
            return await server_name(admin, "ann") == "Cinema North"
        await until(is_named)
        assert await server_name(ben, "s2-ben") == await server_name(admin, "s2-ben") == "Cinema South"


async def test_links_lead_to_a_server_the_user_may_see(db):
    """Those of everyone's plays lead to North, because South did not answer the last sync."""
    def version(item_id, title="Film", current=True):
        return MovieIdentity(item_id, title, 2020, "tmdb:5", "42", "emby", current=current)

    await movies_db.update_identities(
        db, [version("42"), version("s2-43"), version("s2-40", "Old Name", current=False)], [])
    await db.execute(
        "INSERT INTO history (session_key, user_id, item_id, item_name, item_type, year, duration_seconds, started_at,"
        " stopped_at) VALUES ('k', 's2-ben', 's2-40', 'Old Name', 'Movie', 2020, 3600, '2026-01-02T20:00:00+00:00',"
        " '2026-01-02T21:00:00+00:00')")
    period = Period.last(365, now=datetime(2026, 2, 1, tzinfo=timezone.utc))

    async def links(scope):
        review = await review_db.get_year_review(db, scope, "s2-ben", 2026)
        return {
            (await stats_db.get_most_watched_movies(db, scope, period))[0]["item_id"],
            (await stats_db.get_recently_watched(db, scope))[0]["item_id"],
            (await stats_db.get_library_top_items(db, scope, "Movie", period))[0]["poster_id"],
            (await stats_db.get_user_most_watched(db, scope, "s2-ben", period))[0]["poster_id"],
            *await review_db.get_top_posters(db, scope, 2026),
            review["movies"][0]["poster_id"],
        }

    assert await links(EVERYONE) == {"42"}
    assert await links(PlayScope(("s2-ben",))) == {"s2-43"}
    # Without a copy there, the ID that was played still has the saved details
    await db.execute("DELETE FROM movie_identity WHERE item_id = 's2-43'")
    assert await links(PlayScope(("s2-ben",))) == {"s2-40"}


class Socket:
    """A browser that is connected to /ws."""

    client = None

    def __init__(self, browser):
        self.cookies = {COOKIE_NAME: browser.cookies[COOKIE_NAME]}
        self.received = []
        self.is_open = asyncio.Event()
        self.is_closed = asyncio.Event()

    async def accept(self):
        self.is_open.set()

    async def close(self, code):
        self.is_closed.set()

    async def send_text(self, text):
        self.received.append(text)

    async def receive_text(self):
        await self.is_closed.wait()
        raise WebSocketDisconnect


async def test_browsers_are_only_told_about_activity_on_their_server(embys, two):  # noqa: F811
    from empulse.web.websocket import websocket_endpoint

    async with two() as (admin, ben), asyncio.TaskGroup() as tasks:
        sockets = Socket(admin), Socket(ben)
        for socket in sockets:
            tasks.create_task(websocket_endpoint(socket))
            await socket.is_open.wait()

        async def both_told():
            return all(socket.received for socket in sockets)
        await until(both_told)

        embys["South"].is_down = True
        async def is_noticed():
            return admin.app.state.connections.clients[1].problem is not None
        await until(is_noticed)
        for socket in sockets:
            socket.received.clear()

        async def admin_told():
            return len(sockets[0].received) >= 3
        await until(admin_told)
        assert sockets[1].received == []
        for socket in sockets:
            socket.is_closed.set()


@pytest.mark.parametrize("ending", ["disabled", "logout", "expired"])
async def test_browsers_are_told_nothing_once_their_session_ends(two, ending):
    from empulse.web.websocket import websocket_endpoint

    async with two() as (admin, ben), asyncio.TaskGroup() as tasks:
        for_admin, for_ben = Socket(admin), Socket(ben)
        for socket in (for_admin, for_ben):
            tasks.create_task(websocket_endpoint(socket))
            await socket.is_open.wait()

        async def told():
            return bool(for_ben.received)
        await until(told)

        if ending == "disabled":
            await admin.put("/api/users/s2-ben/enabled", json={"enabled": False})
        elif ending == "logout":
            await ben.post("/logout")
        else:
            await get_db().execute(
                "UPDATE login_sessions SET expires_at = '2020-01-01T00:00:00+00:00' WHERE emby_user_id = 's2-ben'")
            await get_db().commit()
        async with asyncio.timeout(3):
            await for_ben.is_closed.wait()
        for_admin.received.clear()
        for_ben.received.clear()

        async def admin_told():
            return len(for_admin.received) >= 3
        await until(admin_told)
        assert for_ben.received == [] and not for_admin.is_closed.is_set()
        for_admin.is_closed.set()


async def test_libraries_of_an_earlier_server_without_a_prefix(db):
    """From before the update, when IDs did not tell servers apart. Their number does."""
    await db.execute("INSERT INTO servers (id, emby_id, id_prefix) VALUES (1, 'old', ''), (2, 'now', '')")
    await db.execute("INSERT INTO users (emby_user_id, server_id) VALUES ('ann', 'now'), ('new', NULL)")
    await db.execute(
        "INSERT INTO libraries (emby_library_id, name, server_id) VALUES ('1', 'Old', 1), ('2', 'Now', 2), ('3', 'Unknown', NULL)")

    async def names(scope):
        return [library["name"] for library in await libraries_db.get_all_libraries(db, scope)]

    assert await names(EVERYONE) == ["Now", "Old", "Unknown"]
    assert await names(PlayScope(("ann",))) == ["Now", "Unknown"]
    assert await names(PlayScope(("s2-ben",))) == []


@pytest.mark.parametrize("url", ["/api/recently-added", "/api/unwatched", "/item/60?type=series&name=Show"])
async def test_server_that_replaced_the_only_one_stays_closed(embys, start, monkeypatch, url):  # noqa: F811
    """Someone signed in on the earlier one, while Empulse kept running."""
    of_north, of_south = r'from North|/item/42\b|"42"', r"from South|\bs2-"
    async with start("North") as admin, another_browser(admin.app) as sam:
        await synced("ann", "sam")
        await enable(admin, "sam")
        assert await sign_in(sam, "sam", "North-sam") == "/"
        assert re.search(of_north, (await sam.get(url)).text)

        embys["North"].is_down = True

        async def is_noticed():
            return admin.app.state.emby_client.problem is not None
        await until(is_noticed)
        monkeypatch.setattr("empulse.config.settings.poll_interval", 60)  # the request is what notices the other server
        await asyncio.sleep(0.1)
        embys["South"].users = ["ben"]  # with a user of North, it would be North under a new ID
        embys["North"] = embys["South"]
        emby_cache._answers.clear()
        for _ in range(2):
            page = re.sub(r'nonce="[^"]*"', "", (await sam.get(url)).text)  # random, so it can contain "s2-"
            assert not re.search(of_south, page)
        assert re.search(of_south, (await admin.get(url)).text)
