"""Movies and series that are on several servers, on a running Empulse."""

import re

import httpx
import pytest

from empulse.database import get_db
from empulse.db import history as history_db, movies as movies_db
from tests.test_server_outages import Cinema, cinemas, start, streaming, synced, until  # noqa: F401


class Library(Cinema):
    """A fake Emby with a library that answers what is asked."""

    def __init__(self, name, *users, items=()):
        super().__init__(name, *users)
        self.is_playing = False
        self.items = list(items)
        self.user_data = {}  # by user and item ID, what Emby has as UserData

    def answer(self, request):
        user = re.fullmatch(r"/Users/(\w+)/Items", request.url.path)
        if (request.url.path != "/Items" and not user) or self.is_down:
            return super().answer(request)
        asked = request.url.params
        items = self.items
        if user:
            wanted = {"IsPlayed": "Played", "IsResumable": "PlaybackPositionTicks"}.get(asked.get("Filters"))
            of_user = self.user_data.get(user[1], {})
            items = [item | {"UserData": of_user.get(item["Id"], {"Played": False})} for item in items]
            items = [item for item in items if not wanted or item["UserData"].get(wanted)]
            if asked["SortBy"] == "DatePlayed":
                items.sort(key=lambda item: item["UserData"].get("LastPlayedDate", ""), reverse=True)
            if "UserDataLastPlayedDate" not in asked.get("Fields", ""):  # Emby only sends it when asked
                items = [i | {"UserData": {k: v for k, v in i["UserData"].items() if k != "LastPlayedDate"}} for i in items]
        found = [
            item for item in items
            if ("Ids" not in asked or item["Id"] in asked["Ids"].split(","))
            and item["Type"] in asked.get("IncludeItemTypes", item["Type"]).split(",")
            and asked.get("SearchTerm", "").lower() in item["Name"].lower()
        ]
        return httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})


def movie(item_id, tmdb, overview, name="Film"):
    return {"Id": item_id, "Name": name, "Type": "Movie", "ProductionYear": 2020, "ProviderIds": {"Tmdb": tmdb},
            "Overview": overview, "RunTimeTicks": 60_000_000_000}


def series(item_id, name, overview):
    return {"Id": item_id, "Name": name, "Type": "Series", "Overview": overview}


@pytest.fixture
def libraries(cinemas):  # noqa: F811
    # The same IDs for different titles
    cinemas["North"] = Library("North", "ann", items=[
        movie("42", "5", "Film from North"), movie("43", "9", "Another", name="Another"),
        series("60", "Show", "Show from North"), series("61", "Show 2", "Wrong show"),
    ])
    cinemas["South"] = Library("South", "ben", items=[
        movie("43", "5", "Film from South"), movie("42", "8", "Unrelated", name="Unrelated"),
        series("61", "Show", "Show from South"),
    ])
    return cinemas


async def add_play(item_id, user, day, **fields):
    await history_db.insert_history(get_db(), {
        "session_key": "k", "user_id": user, "user_name": user, "item_id": item_id, "item_name": "Film",
        "item_type": "Movie", "year": 2020, "runtime_ticks": 60_000_000_000, "duration_seconds": 3600,
        "started_at": f"2026-01-{day:02d}T20:00:00+00:00", "stopped_at": f"2026-01-{day:02d}T21:00:00+00:00",
        **fields,
    })


async def add_plays():
    await add_play("42", "ann", 1)
    await add_play("s2-43", "s2-ben", 2)
    show = {"item_type": "Episode", "item_name": "Pilot", "series_name": "Show"}
    await add_play("70", "ann", 3, series_id="60", **show)
    await add_play("s2-71", "s2-ben", 4, series_id="s2-61", **show)


def identified(*item_ids):
    async def condition():
        known = await movies_db.get_identities(get_db())
        return {row.item_id for row in known.values() if row.movie_key == "tmdb:5"} >= set(item_ids)
    return until(condition)


ALL_PLAYS = '<span class="stat-big accent">2</span>'
MOVIE = "/item/s2-43"
SERIES = "/item/s2-61?type=series&name=Show"


async def test_item_pages_show_the_plays_from_all_servers(libraries, start):  # noqa: F811
    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        await add_plays()
        for path, text in (
            ("/item/42", "Film from North"), (MOVIE, "Film from South"),
            ("/item/60?type=series&name=Show", "Show from North"), (SERIES, "Show from South"),
        ):
            page = (await browser.get(path)).text
            assert text in page and ALL_PLAYS in page, path


@pytest.mark.parametrize("is_disconnected", [False, True])
async def test_title_opens_on_a_connected_server(libraries, start, is_disconnected):  # noqa: F811
    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        await add_plays()
        libraries["South"].is_down = True
        if not is_disconnected:
            await assert_opens_north(browser)
    if is_disconnected:
        async with start("North") as browser:
            await synced("ann")
            await assert_opens_north(browser)


async def assert_opens_north(browser):
    for path, text in ((MOVIE, "Film from North"), (SERIES, "Show from North")):
        page = (await browser.get(path)).text
        assert text in page and ALL_PLAYS in page and "item-notice" not in page, path


@pytest.mark.parametrize("is_disconnected", [False, True])
async def test_title_on_no_connected_server_is_built_from_the_history(libraries, start, is_disconnected):  # noqa: F811
    async with start("North", "South") as browser:
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        await add_plays()
        libraries["South"].is_down = True
        # Gone there, and another title with a similar name is not the same
        libraries["North"].items = libraries["North"].items[1:2] + libraries["North"].items[3:]
        if not is_disconnected:
            await assert_built_from_history(browser, "Emby is currently unreachable.")
    if is_disconnected:
        async with start("North") as browser:
            await synced("ann")
            await assert_built_from_history(browser, "The Emby server of this item is not connected.")


async def assert_built_from_history(browser, notice):
    for path, title in ((MOVIE, "Film"), (SERIES, "Show")):
        page = (await browser.get(path)).text
        assert f"{title}</h1>" in page and ALL_PLAYS in page and notice in page, path
        assert "Another" not in page and "Wrong show" not in page
