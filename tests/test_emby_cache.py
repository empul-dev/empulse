"""Pages must not ask Emby again for what it has just answered, nor keep a failure."""

import asyncio
import gc
import weakref

from empulse.emby import cache as emby_cache
from tests.test_media_cache import emby  # noqa: F401
from tests.test_web import client  # noqa: F401


class FakeCatalog:
    """A library of series that is paged like Emby's."""

    def __init__(self, count):
        self.names = [f"Show {i:04d}" for i in range(count)]
        self.calls = 0
        self.fail = False
        self.wait = None

    async def get_catalog_page(self, limit=100, start_index=0, search="", parent_id="", include_item_types=""):
        self.calls += 1
        if self.wait:
            await self.wait.wait()
        if self.fail:
            raise RuntimeError("Emby is down")
        names = [n for n in self.names if search in n]
        return {
            "items": [{"Id": n[-4:], "Name": n, "Type": "Series"} for n in names[start_index:start_index + limit]],
            "total": len(names),
        }

    async def get_recently_added(self, limit=10, item_type=""):
        self.calls += 1
        if self.fail:
            raise RuntimeError("Emby is down")
        return [{"Id": n[-4:], "Name": n, "Type": "Movie"} for n in self.names[:limit]]


async def unwatched(client, query=""):  # noqa: F811
    return (await client.get(f"/api/unwatched?{query}")).json()


async def test_paging_and_sorting_unwatched_loads_the_catalog_once(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(2500)
    first = await unwatched(client)
    assert (first["total"], first["items"][0]["name"]) == (2500, "Show 0000")
    loaded = catalog.calls

    assert (await unwatched(client, "page=2"))["items"][0]["name"] == "Show 0048"
    assert (await unwatched(client, "sort=name_desc"))["items"][0]["name"] == "Show 2499"
    assert catalog.calls == loaded

    assert (await unwatched(client, "search=2499"))["total"] == 1
    assert catalog.calls == loaded + 1


async def test_a_failed_catalog_is_asked_for_again(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(3)
    catalog.fail = True
    assert (await unwatched(client))["error"]
    catalog.fail = False
    assert (await unwatched(client))["total"] == 3


async def test_a_failure_nobody_waited_for_is_not_kept(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(3)
    catalog.fail, catalog.wait = True, asyncio.Event()
    request = asyncio.create_task(emby_cache.get_catalog(catalog, "", "", "Movie,Series,Audio"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    request.cancel()  # the browser went away
    await asyncio.gather(request, return_exceptions=True)
    catalog.wait.set()
    await asyncio.sleep(0.01)

    catalog.fail = False
    assert (await unwatched(client))["total"] == 3


async def test_requests_at_the_same_time_share_one_answer(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(3)
    results = await asyncio.gather(*[unwatched(client) for _ in range(5)])
    assert [r["total"] for r in results] == [3] * 5
    assert catalog.calls == 1


async def test_the_catalog_is_loaded_again_when_it_is_too_old(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(emby_cache, "CATALOG_SECONDS", 0.05)
    catalog = client._test_app.state.emby_client = FakeCatalog(3)
    assert (await unwatched(client))["total"] == 3
    catalog.names.append("Show 0003")
    await asyncio.sleep(0.1)
    assert (await unwatched(client))["total"] == 4


async def test_recently_added_is_asked_for_once(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(3)
    catalog.fail = True
    await client.get("/api/recently-added")
    catalog.fail = False
    for _ in range(3):
        assert "Show 0002" in (await client.get("/api/recently-added")).text
    assert catalog.calls == 2


async def test_avatars_are_asked_for_once_but_not_after_a_failure(client, emby):  # noqa: F811
    emby.reply = None
    assert "svg" in (await client.get("/api/img/user/u1?name=Alice")).headers["content-type"]
    asked = len(emby.requests)
    emby.reply = 404  # no picture, so the initial is drawn
    for name in ("Alice", "Bob"):
        assert f">{name[0]}<" in (await client.get(f"/api/img/user/u1?name={name}")).text
    assert len(emby.requests) == asked + 1


async def test_searches_do_not_push_out_the_catalog(client):  # noqa: F811
    catalog = client._test_app.state.emby_client = FakeCatalog(60)
    await unwatched(client)
    for i in range(2 * emby_cache.MAX_ANSWERS):
        await unwatched(client, f"search={i:04d}")
    loaded = catalog.calls
    assert (await unwatched(client))["total"] == 60
    assert catalog.calls == loaded


async def test_answers_that_were_pushed_out_free_their_memory():
    class Item(dict):
        """A dict that can have weak references."""

    class Catalog:
        async def get_catalog_page(self, search, **kwargs):
            item = Item(Id=search)
            items.append(weakref.ref(item))
            return {"items": [item], "total": 1}

    items = []
    catalog = Catalog()
    for i in range(10 * emby_cache.MAX_ANSWERS):
        await emby_cache.get_catalog(catalog, str(i), "", "Movie")
    await asyncio.sleep(0)
    gc.collect()
    assert sum(item() is not None for item in items) == emby_cache.MAX_ANSWERS
