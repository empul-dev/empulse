"""Item pages and images must survive an Emby outage and the removal of an item."""

import asyncio
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from empulse.db import history as history_db
from empulse.emby import client as client_mod
from empulse.emby.client import EmbyClient
from empulse.emby.server import EmbyServer
from empulse.web import api as api_mod, router as router_mod
from empulse.web.media_cache import MediaCache
from empulse.web.poster_cache import PosterWallCache
from tests.test_web import client  # noqa: F401

SERVER = EmbyServer("http://localhost:8096")
UNREACHABLE = "Emby is currently unreachable."
DELETED = "This item is no longer in Emby."
SAVED = "Showing saved details."


class FakeEmby:
    """Answers image requests; `reply` is a status, (type, content), or None while down."""

    def __init__(self):
        self.reply = ("image/jpeg", b"poster")
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.reply is None:
            raise httpx.ConnectError("down")
        if isinstance(self.reply, int):
            return httpx.Response(self.reply)
        content_type, content = self.reply
        return httpx.Response(200, content=content, headers={"content-type": content_type})


def answer_requests(monkeypatch, answer):
    """New HTTP clients get their responses from *answer*."""
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(answer), **kw),
    )


def install_fake_emby(fake, client, monkeypatch):  # noqa: F811
    """Empulse asks *fake* instead of Emby, and does not wait before a second attempt."""
    answer_requests(monkeypatch, fake)

    async def no_sleep(_):
        pass

    monkeypatch.setattr(client_mod.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(api_mod, "_last_image_warning", float("-inf"))
    client._test_app.state.emby_client = EmbyClient(SERVER)
    return fake


@pytest.fixture
def emby(client, monkeypatch):  # noqa: F811
    return install_fake_emby(FakeEmby(), client, monkeypatch)


@pytest.fixture
def cache_dir(tmp_path):
    return tmp_path / "cache"


@pytest.fixture
def app_client(client, cache_dir):  # noqa: F811
    client._test_app.state.media_cache = MediaCache(cache_dir, SERVER)
    return client


def expire(cache_dir):
    old = time.time() - 7200
    for path in cache_dir.iterdir():
        os.utime(path, (old, old))


IMAGE_PATHS = ["/api/img/42?w=400", "/api/img/backdrop/42"]


@pytest.mark.parametrize("path", IMAGE_PATHS)
@pytest.mark.parametrize("failure", [None, 503, 404, ("text/html", b"<h1>Bad gateway</h1>")])
async def test_saved_image_is_served_when_emby_cannot(app_client, emby, cache_dir, path, failure):
    r = await app_client.get(path)
    assert (r.content, r.headers["content-type"]) == (b"poster", "image/jpeg")

    expire(cache_dir)
    emby.reply = failure
    emby.requests.clear()
    r = await app_client.get(path)
    assert (r.content, r.headers["content-type"]) == (b"poster", "image/jpeg")
    assert r.headers["cache-control"] == "private, max-age=300"
    assert len(emby.requests) == 1
    assert emby.requests[0].extensions["timeout"]["connect"] == 3


@pytest.mark.parametrize("path", IMAGE_PATHS)
async def test_image_is_reused_while_fresh_and_refreshed_after(app_client, emby, cache_dir, path):
    await app_client.get(path)
    emby.reply = ("image/png", b"new poster")
    assert (await app_client.get(path)).content == b"poster"
    assert len(emby.requests) == 1

    expire(cache_dir)
    assert (await app_client.get(path)).content == b"new poster"
    assert (await app_client.get(path)).headers["content-type"] == "image/png"
    assert len(emby.requests) == 2


async def test_other_width_only_replaces_a_failed_request(app_client, emby):
    await app_client.get("/api/img/42?w=300")
    emby.reply = ("image/jpeg", b"larger")
    assert (await app_client.get("/api/img/42?w=400")).content == b"larger"
    emby.reply = None
    assert (await app_client.get("/api/img/42?w=150")).content == b"larger"


@pytest.mark.parametrize("path", IMAGE_PATHS)
@pytest.mark.parametrize("failure, cache_control, attempts", [
    (None, "no-store", 2),
    (503, "no-store", 2),
    (("text/html", b"<h1>Bad gateway</h1>"), "no-store", 2),
    (404, "public, max-age=300", 1),
])
async def test_placeholder_without_a_copy(
    app_client, emby, cache_dir, path, failure, cache_control, attempts
):
    emby.reply = failure
    r = await app_client.get(path)
    assert r.headers["content-type"] == "image/svg+xml"
    assert r.headers["cache-control"] == cache_control
    assert len(emby.requests) == attempts
    assert not cache_dir.exists()


class EmbyWithItems:
    """Answers like Emby 4.10: 500 for the poster of an item it does not have, 404 for its backdrop
    and if only the image is missing."""

    def __init__(self):
        self.posters = {}  # by the IDs of the items, None for an item without a poster
        self.image_failures = 0  # how many of the next requests for an image fail
        self.item_answer = None  # instead of the item
        self.requests = []

    def __call__(self, request):
        self.requests.append(request.url.path)
        if request.url.path == "/Items":
            found = [{"Id": i} for i in request.url.params["Ids"].split(",") if i in self.posters]
            return self.item_answer or httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})
        _, _, item_id, _, kind = request.url.path.split("/")
        if kind == "Backdrop" and item_id not in self.posters:
            return httpx.Response(404)
        if self.image_failures or item_id not in self.posters:
            self.image_failures = max(0, self.image_failures - 1)
            return httpx.Response(500, text="Object reference not set to an instance of an object.")
        if self.posters[item_id] is None:
            return httpx.Response(404)
        return httpx.Response(200, content=self.posters[item_id], headers={"content-type": "image/jpeg"})


@pytest.fixture
def emby_with_items(app_client, monkeypatch):
    return install_fake_emby(EmbyWithItems(), app_client, monkeypatch)


@pytest.mark.parametrize("path", IMAGE_PATHS)
async def test_deleted_item_has_a_placeholder_without_a_second_attempt(app_client, emby_with_items, path):
    r = await app_client.get(path)
    assert r.headers["content-type"] == "image/svg+xml"
    assert r.headers["cache-control"] == "public, max-age=300"
    assert len([p for p in emby_with_items.requests if "/Images/" in p]) == 1


async def test_error_that_passes_does_not_hide_a_poster(app_client, emby_with_items):
    emby_with_items.posters["42"] = b"poster"
    emby_with_items.image_failures = 1
    assert (await app_client.get("/api/img/42")).content == b"poster"

    emby_with_items.posters["43"] = b"poster"
    emby_with_items.image_failures = 2
    r = await app_client.get("/api/img/43")
    assert (r.headers["content-type"], r.headers["cache-control"]) == ("image/svg+xml", "no-store")
    assert (await app_client.get("/api/img/43")).content == b"poster"


@pytest.mark.parametrize("answer", [
    httpx.Response(500), httpx.Response(503), httpx.Response(401, json={"Items": []}),
    httpx.Response(200, html="<h1>Starting</h1>"), httpx.Response(200, json={}), httpx.Response(200, json=[]),
])
async def test_item_counts_as_deleted_only_if_emby_says_so(app_client, emby_with_items, answer):
    emby_with_items.item_answer = answer
    r = await app_client.get("/api/img/42")
    assert (r.headers["content-type"], r.headers["cache-control"]) == ("image/svg+xml", "no-store")


async def test_unclear_answer_about_the_item_keeps_the_error_of_the_image(app_client, emby_with_items, caplog, monkeypatch):
    monkeypatch.setattr("empulse.web.api._last_image_warning", float("-inf"))
    emby_with_items.item_answer = httpx.Response(200, json={})
    await app_client.get("/api/img/42")
    assert "HTTP 500" in caplog.text


async def test_nothing_is_asked_about_the_item_if_there_is_no_further_attempt(app_client, emby_with_items, cache_dir):
    """An Emby that is starting can leave that question open for seconds."""
    emby_with_items.posters["42"] = b"poster"
    await app_client.get("/api/img/42")
    expire(cache_dir)
    emby_with_items.image_failures = 1
    emby_with_items.requests.clear()
    assert (await app_client.get("/api/img/42")).content == b"poster"
    emby_with_items.image_failures = 2
    await app_client.get("/api/img/43")
    assert [path for path in emby_with_items.requests if path == "/Items"] == ["/Items"]  # only for the one without a copy


async def test_saved_poster_of_a_deleted_item_stays(app_client, emby_with_items, cache_dir):
    emby_with_items.posters["42"] = b"poster"
    await app_client.get("/api/img/42")
    expire(cache_dir)
    del emby_with_items.posters["42"]
    r = await app_client.get("/api/img/42")
    assert (r.content, r.headers["cache-control"]) == (b"poster", "private, max-age=300")


async def test_poster_that_emby_gets_later_appears(app_client, emby_with_items):
    for before in ({}, {"42": None}):  # no item yet, then an item without a poster
        emby_with_items.posters = before
        r = await app_client.get("/api/img/42")
        assert (r.headers["content-type"], r.headers["cache-control"]) == ("image/svg+xml", "public, max-age=300")
    emby_with_items.posters = {"42": b"poster"}
    assert (await app_client.get("/api/img/42")).content == b"poster"


async def test_avatar_falls_back_to_generated_image(app_client, emby):
    emby.reply = None
    r = await app_client.get("/api/img/user/u1?name=Alice")
    assert r.headers["content-type"] == "image/svg+xml"
    assert ">A</text>" in r.text


SVG_WITH_SCRIPT = b'<svg xmlns="http://www.w3.org/2000/svg"><script href="https://unpkg.com/x"/></svg>'


@pytest.mark.parametrize("path", [*IMAGE_PATHS, "/api/img/user/u1?name=Alice"])
@pytest.mark.parametrize("content_type", ["image/svg+xml", "Image/SVG+XML; charset=utf-8", "image/x-unknown"])
async def test_images_that_could_run_scripts_are_not_passed_on(app_client, emby, path, content_type):
    emby.reply = (content_type, SVG_WITH_SCRIPT)
    r = await app_client.get(path)
    assert r.status_code == 200
    assert "<script" not in r.text
    assert len(emby.requests) == 1  # asking again would not change it


async def test_login_wall_leaves_out_what_is_not_an_image(client, monkeypatch):  # noqa: F811
    """These routes need no login, so an error page of a proxy must not end up there."""

    def answer(request):
        if request.url.path == "/Items":
            return httpx.Response(200, json={"Items": [{"Id": "1"}, {"Id": "2"}]})
        if request.url.path == "/Items/1/Images/Primary":
            return httpx.Response(200, html="<h1>Bad gateway</h1>")
        return httpx.Response(200, content=b"poster", headers={"content-type": "image/jpeg"})

    answer_requests(monkeypatch, answer)
    wall = client._test_app.state.poster_cache = PosterWallCache(EmbyClient(SERVER))
    refreshing = asyncio.create_task(wall.run())
    try:
        async with asyncio.timeout(2):
            while not wall.item_ids:
                await asyncio.sleep(0)
    finally:
        refreshing.cancel()

    assert (await client.get("/api/random-posters")).json() == ["2"]
    assert (await client.get("/api/login-posters/2")).content == b"poster"
    assert (await client.get("/api/login-posters/1")).status_code == 404


async def test_images_that_hang_do_not_hold_up_other_requests():
    """Over real connections, because a mock transport has no limit on them."""
    hanging = []  # referenced, or Python would close the connections

    async def answer(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        if b"/Images/" in request:
            hanging.append(writer)
            return
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n[]")

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    emby_client = EmbyClient(EmbyServer(f"http://127.0.0.1:{port}"))
    images = [asyncio.create_task(emby_client.get_item_image(str(i), "Primary", 100)) for i in range(110)]
    try:
        async with asyncio.timeout(5):
            while len(hanging) < 100:  # the default limit of httpx
                await asyncio.sleep(0.01)
            assert await emby_client.get_sessions() == []
    finally:
        for image in images:
            image.cancel()
        await asyncio.gather(*images, return_exceptions=True)
        await emby_client.close()
        for writer in hanging:
            writer.close()
        server.close()


async def test_failed_images_are_logged_once_without_the_key(app_client, emby, caplog):
    app_client._test_app.state.emby_client = EmbyClient(EmbyServer(SERVER.url, "secret-key"))
    emby.reply = None
    for item_id in ("41", "42", "43"):
        await app_client.get(f"/api/img/{item_id}")
    [record] = [r for r in caplog.records if r.name == "empulse.api"]
    assert "41" in record.getMessage() and "ConnectError" in record.getMessage()
    assert emby.requests[0].headers["x-emby-token"] == "secret-key"
    assert "secret-key" not in caplog.text


async def test_cached_image_requires_login_and_valid_id(app_client, emby):
    await app_client.get("/api/img/42?w=400")
    assert (await app_client.get("/api/img/4.2")).status_code == 400
    app_client.cookies.clear()
    r = await app_client.get("/api/img/42?w=400", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/login"


async def test_entries_belong_to_one_emby_server(cache_dir):
    old = MediaCache(cache_dir, EmbyServer("http://old:8096"))
    await old.put_image("Primary", "42", 400, b"old", "image/jpeg")
    await old.put_item("42", {"Name": "Old"})
    new = MediaCache(cache_dir, EmbyServer("http://new:8096"))
    assert await new.get_image("Primary", "42", 400) is None
    assert await new.get_item("42") == {}
    assert await MediaCache(cache_dir, EmbyServer("http://old:8096/")).get_item("42") == {"Name": "Old"}


async def test_size_cap_evicts_oldest_and_leaves_foreign_files(cache_dir):
    cache_dir.mkdir()
    foreign = cache_dir / "someone-elses-file"
    foreign.write_bytes(b"x" * 5000)
    os.utime(foreign, (0, 0))
    cache = MediaCache(cache_dir, SERVER, max_bytes=1000)
    for i in range(12):
        await cache.put_image("Primary", str(i), 400, b"x" * 100, "image/jpeg")
        for path in cache_dir.iterdir():  # age everything, so the order is unambiguous
            stat = path.stat()
            os.utime(path, (stat.st_atime, stat.st_mtime - 10))
    assert await cache.get_image("Primary", "0", 400) is None
    assert await cache.get_image("Primary", "11", 400) is not None
    assert sum(p.stat().st_size for p in cache_dir.iterdir() if p != foreign) <= 1000
    assert foreign.exists()


async def test_only_raster_images_are_stored(cache_dir):
    cache = MediaCache(cache_dir, SERVER)
    await cache.put_image("Primary", "42", 400, b"<svg/>", "image/svg+xml")
    assert await cache.get_image("Primary", "42", 400) is None


async def test_unusable_directory_is_logged_once(app_client, emby, tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    app_client._test_app.state.media_cache = MediaCache(blocker / "cache", SERVER)
    for _ in range(2):
        assert (await app_client.get("/api/img/42")).content == b"poster"
    assert len([r for r in caplog.records if r.name == "empulse.media_cache"]) == 1


async def test_reads_do_not_wait_for_hanging_dns_lookups(cache_dir):
    cache = MediaCache(cache_dir, SERVER)
    await cache.put_item("42", {"Name": "Film"})
    loop = asyncio.get_running_loop()
    release = threading.Event()
    default = ThreadPoolExecutor(max_workers=1)  # getaddrinfo runs on the default executor
    loop.set_default_executor(default)
    hanging = loop.run_in_executor(None, release.wait, 10)
    try:
        assert await asyncio.wait_for(cache.get_item("42"), timeout=2) == {"Name": "Film"}
    finally:
        release.set()
        await hanging


async def test_memory_database_has_no_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache = MediaCache.beside_database(":memory:", SERVER)
    await cache.put_item("42", {"Name": "Film"})
    assert await cache.get_item("42") == {}
    assert not list(tmp_path.iterdir())


# --- Item page ---


class FakeEmbyClient:
    def owns(self, item_id):
        return True

    def __init__(self, items):
        self.items = items
        self.down = False
        self.requested = []

    async def get_item(self, item_id):
        self.requested.append(item_id)
        if self.down:
            raise httpx.ConnectError("down")
        return self.items.get(item_id, {})


FILM = {"Id": "42", "Name": "Test Film", "Type": "Movie", "Overview": "Saved overview"}
SERIES = {"Id": "s1", "Name": "Test Show", "Type": "Series", "Overview": "Series overview"}
EPISODE = {"Id": "e1", "Name": "Pilot", "Type": "Episode", "SeriesId": "s1",
           "SeriesName": "Test Show", "Overview": "Episode overview"}


@pytest.fixture
def library(app_client, monkeypatch):
    monkeypatch.setattr(router_mod.settings, "emby_api_key", "key")
    fake = FakeEmbyClient({"42": FILM, "s1": SERIES, "e1": EPISODE})
    app_client._test_app.state.emby_client = fake
    return fake


async def add_play(client, **fields):  # noqa: F811
    await history_db.insert_history(client._test_db, {
        "session_key": "k", "user_id": "u1", "user_name": "Alice",
        "started_at": "2026-01-01T20:00:00", "stopped_at": "2026-01-01T21:00:00",
        "duration_seconds": 3600, **fields,
    })


def go_down(library):
    library.down = True


def delete_all(library):
    library.items.clear()


FAILURES = pytest.mark.parametrize("fail, sentence", [(go_down, UNREACHABLE), (delete_all, DELETED)])


async def test_item_page_normal_has_no_notice(app_client, library):
    r = await app_client.get("/item/42")
    assert "Saved overview" in r.text
    assert "item-notice" not in r.text


@FAILURES
async def test_item_page_uses_saved_metadata(app_client, library, fail, sentence):
    await app_client.get("/item/42")
    fail(library)
    r = await app_client.get("/item/42")
    assert "Saved overview" in r.text
    assert f"{sentence} {SAVED}" in r.text


@FAILURES
async def test_item_page_with_only_history(app_client, library, fail, sentence):
    await add_play(app_client, item_id="42", item_name="Played Film", item_type="Movie",
                   stream_info='{"video": {"codec": "HEVC", "height": 2160}}')
    fail(library)
    r = await app_client.get("/item/42")
    assert "Played Film" in r.text
    assert "2160p" in r.text
    assert f"{sentence} {SAVED}" in r.text


@FAILURES
async def test_item_page_with_nothing(app_client, library, fail, sentence):
    fail(library)
    r = await app_client.get("/item/42")
    assert r.status_code == 200
    assert sentence in r.text
    assert SAVED not in r.text


async def test_item_page_without_api_key_has_no_notice(app_client, library, monkeypatch):
    monkeypatch.setattr(router_mod.settings, "emby_api_key", "")
    library.down = True
    r = await app_client.get("/item/42")
    assert r.status_code == 200
    assert "item-notice" not in r.text


async def test_series_page_asks_a_dead_server_once(app_client, library):
    url = "/item/e1?type=series&name=Test%20Show"
    await app_client.get(url)
    library.requested.clear()
    library.down = True
    r = await app_client.get(url)
    assert library.requested == ["e1"]
    assert "Series overview" in r.text
    assert f"{UNREACHABLE} {SAVED}" in r.text


async def test_series_found_through_history_during_outage(app_client, library):
    await add_play(app_client, item_id="e1", item_name="Pilot", item_type="Episode",
                   series_name="Test Show", series_id="s1")
    await app_client.get("/item/s1?type=series&name=Test%20Show")
    library.requested.clear()
    library.down = True
    r = await app_client.get("/item/e1?type=series&name=Test%20Show")
    assert library.requested == ["e1"]
    assert "Series overview" in r.text
    assert UNREACHABLE in r.text


@pytest.mark.parametrize("episode_seen", [True, False])
async def test_deleted_episode_of_existing_series_has_no_notice(app_client, library, episode_seen):
    await add_play(app_client, item_id="e1", item_name="Pilot", item_type="Episode",
                   series_name="Test Show", series_id="s1")
    url = "/item/e1?type=series&name=Test%20Show"
    if episode_seen:
        await app_client.get(url)
    del library.items["e1"]
    r = await app_client.get(url)
    assert "Series overview" in r.text
    assert "item-notice" not in r.text


async def test_unavailable_series_leaves_live_episode_without_notice(app_client, library):
    del library.items["s1"]
    r = await app_client.get("/item/e1?type=series&name=Test%20Show")
    assert "Episode overview" in r.text
    assert "item-notice" not in r.text


EMBY_TMDB_URL = "https://www.themoviedb.org/from-emby"


@pytest.mark.parametrize("url, expected", [
    ("/item/42", "https://www.themoviedb.org/movie/95612"),
    ("/item/s1?type=series&name=Test%20Show", "https://www.themoviedb.org/tv/95612"),
    ("/item/e1?type=series&name=Test%20Show", "https://www.themoviedb.org/tv/95612"),
    ("/item/e1", EMBY_TMDB_URL),  # an episode's ID leads to neither a movie nor a series
])
async def test_tmdb_link_matches_the_item_type(app_client, library, url, expected):
    library.items = {
        item_id: {**item, "ProviderIds": {"Tmdb": "95612"},
                  "ExternalUrls": [{"Name": "TheMovieDb", "Url": EMBY_TMDB_URL}]}
        for item_id, item in library.items.items()
    }
    r = await app_client.get(url)
    assert re.findall(r'href="(https://www\.themoviedb\.org/[^"]*)"', r.text) == [expected]


@pytest.mark.parametrize("item_id", ["42%0AForged", "42%0A", "42%0D", "a%20b", "4" * 65])
async def test_item_page_refuses_what_is_no_id(app_client, emby, caplog, item_id):
    emby.reply = None
    assert (await app_client.get(f"/item/{item_id}")).status_code == 400
    assert not emby.requests
    assert not [r for r in caplog.records if r.name == "empulse.router"]
