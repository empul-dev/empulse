"""What an admin can delete to free disk space, on a running Empulse."""

import re
from datetime import datetime, timedelta, timezone
from html import unescape

import httpx
import pytest

from empulse.database import get_db
from empulse.db import history as history_db, servers as servers_db
from empulse.emby import cache as emby_cache
from empulse.web import cleanup
from tests.test_access_per_server import libraries_synced
from tests.test_choose_server import choose
from tests.test_login_per_server import Emby, another_browser, embys, enable, sign_in  # noqa: F401
from tests.test_same_title import identified
from tests.test_server_outages import cinemas, start, streaming, synced  # noqa: F401

GB = 10**9
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def ask_emby_every_time(monkeypatch):
    monkeypatch.setattr(emby_cache, "CATALOG_SECONDS", 0)


def ago(years: float) -> str:
    """As Emby writes it, with seven digits."""
    return (NOW - timedelta(days=365.25 * years)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def month(years: float) -> str:
    return (NOW - timedelta(days=365.25 * years)).strftime("%b %Y")


def source(name, size):
    return {"Id": name, "Path": f"/media/{name}.mkv", "Protocol": "File"} | ({"Size": size} if size is not None else {})


def movie(item_id, name, size=GB, added=4.0, tmdb="", year=2020, sources=None):
    return {
        "Id": item_id, "Name": name, "Type": "Movie", "ProductionYear": year, "DateCreated": ago(added),
        "ProviderIds": {"Tmdb": tmdb} if tmdb else {}, "RunTimeTicks": 60_000_000_000,
        "MediaSources": sources or [source(item_id, size)],
    }


def series(item_id, name, *episodes, year=2010):
    """Each episode is its ID, size and age."""
    return [
        {"Id": item_id, "Name": name, "Type": "Series", "ProductionYear": year, "DateCreated": ago(9)},
        *({"Id": i, "Name": "Pilot", "Type": "Episode", "SeriesId": item_id, "SeriesName": name,
           "DateCreated": ago(age), "Path": f"/media/{i}.mkv"} | ({"Size": size} if size else {})
          for i, size, age in episodes),
    ]


def played(years=None):
    return {"Played": True} | ({"LastPlayedDate": ago(years)} if years is not None else {})


async def add_play(item_id, years, user="ann", seconds=3600, **fields):
    started = NOW - timedelta(days=365.25 * years)
    await history_db.insert_history(get_db(), {
        "session_key": "k", "user_id": user, "user_name": user, "item_id": item_id, "item_name": "Film",
        "item_type": "Movie", "year": 2020, "runtime_ticks": 60_000_000_000, "duration_seconds": seconds,
        "started_at": started.isoformat(), "stopped_at": (started + timedelta(seconds=seconds)).isoformat(), **fields,
    })
    await servers_db.assign_plays(get_db())


async def ask(browser, query="") -> str:
    answer = await browser.get(f"/api/cleanup-table?{query}")
    assert answer.status_code == 200
    return answer.text


def rows(page: str) -> dict[str, str]:
    """The text of each row by title, in their order."""
    found = {}
    for row in re.findall(r"<tr>(.*?)</tr>", page.partition("<tbody>")[2], re.S):
        name = unescape(re.search(r'class="title-text">([^<]+)<', row)[1])
        assert name not in found, f"{name} has two rows"
        found[name] = " ".join(unescape(re.sub(r"<[^>]+>", " ", row)).split())
    return found


async def listed(browser, query="") -> dict[str, str]:
    return rows(await ask(browser, query))


async def test_each_title_has_one_date_it_is_unused_since(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [
        movie("1", "Played long ago", added=8), movie("2", "Played lately", added=8),
        movie("3", "Never played", added=3), movie("4", "Never played but new", added=0.1),
        *series("5", "Old show", ("51", GB, 6), ("52", GB, 2.5)),
        *series("6", "Running show", ("61", GB, 6), ("62", GB, 0.1)),
        movie("7", "Marked by hand", added=8),
    ]
    async with start("North") as admin:
        await synced("ann")
        await add_play("1", 2, item_name="Played long ago")
        await add_play("2", 5, item_name="Played lately")
        await add_play("2", 0.2, item_name="Played lately", seconds=120)  # a short play counts
        north.user_data["sam"] = {"7": played()}

        found = await listed(admin, "sort=name_asc")
        assert list(found) == ["Never played", "Old show", "Played long ago"]
        assert f"Never played, added {month(3)}" in found["Never played"]
        assert f"Never played, added {month(2.5)}" in found["Old show"]
        assert f"Last played {month(2)}" in found["Played long ago"]
        for months, titles in ((6, 3), (24, 2), (36, 0), (60, 0)):
            # Exactly two and three years ago are at the edge
            assert len(await listed(admin, f"unused_for={months}")) in (titles, titles + 1), months

        assert list(await listed(admin, "plays=never&sort=name_asc")) == ["Never played", "Old show"]
        assert list(await listed(admin, "plays=played")) == ["Played long ago"]
        unknown = await listed(admin, "plays=unknown&unused_for=60")
        assert list(unknown) == ["Marked by hand"] and "Played, date unknown" in unknown["Marked by hand"]


async def test_what_emby_knows_of_any_user_counts(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [
        movie("1", "Watched before Empulse"), movie("2", "Later in Emby"), movie("3", "Later in Empulse"),
        movie("4", "Only started"), movie("5", "Known to one user"),
        *series("6", "Show", ("61", GB, 6), ("62", GB, 6)),
    ]
    north.user_data = {
        "ann": {"1": played(3), "2": played(0.1), "3": played(3), "5": played()},
        "sam": {"4": {"Played": False, "PlaybackPositionTicks": 5}, "5": played(2), "62": played(1.5)},
    }
    async with start("North") as admin:
        await synced("ann", "sam")
        await add_play("2", 3, item_name="Later in Emby")
        await add_play("3", 0.1, item_name="Later in Empulse")
        found = await listed(admin)
        assert set(found) == {"Watched before Empulse", "Known to one user", "Show"}
        assert f"Last played {month(3)}" in found["Watched before Empulse"]
        assert f"Last played {month(2)}" in found["Known to one user"]
        assert f"Last played {month(1.5)}" in found["Show"]
        assert set(await listed(admin, "plays=unknown")) == {"Only started"}


async def test_a_title_stopped_after_a_moment_counts(embys, start, monkeypatch):  # noqa: F811
    """Emby has neither a position for it nor counts it as played, only the date."""
    monkeypatch.setattr("empulse.emby.client.ITEMS_PAGE", 2)
    north = embys["North"]
    north.items = [movie(str(i), f"Film {i}") for i in range(1, 8)]
    north.user_data["sam"] = {str(i): {"Played": False, "LastPlayedDate": ago(0.1)} for i in (3, 5, 7)}
    complete = north.answer

    def in_pages(request):
        answer = complete(request)
        asked = request.url.params
        if "StartIndex" not in asked or answer.status_code != 200:
            return answer
        first = int(asked["StartIndex"])
        return httpx.Response(200, json=answer.json() | {
            "Items": answer.json()["Items"][first:first + int(asked["Limit"])]})

    north.answer = in_pages
    async with start("North") as admin:
        await synced("ann", "sam")
        assert set(await listed(admin)) == {"Film 1", "Film 2", "Film 4", "Film 6"}


async def test_plays_of_users_who_are_gone_and_of_replaced_files_count(embys, start):  # noqa: F811
    embys["North"].items = [
        movie("1", "Film"), movie("2", "Again", tmdb=""), movie("3", "Remake", year=2020),
        *series("5", "Show", ("51", GB, 6)),
    ]
    async with start("North") as admin:
        await synced("ann")
        await add_play("1", 0.1, user="deleted")
        await add_play("99", 0.1, item_name="Again")
        await add_play("98", 0.1, item_name="Remake", year=1970)
        await add_play("97", 0.1, item_type="Episode", item_name="Pilot", series_name="Show", series_id="96")
        assert set(await listed(admin)) == {"Remake"}


async def test_a_version_that_only_the_user_list_has_counts(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [movie("1", "Film"), *series("5", "Show", ("51", GB, 6)), movie("3", "Other")]
    complete = north.answer
    hidden = [movie("2", "Film"), {"Id": "59", "Name": "Pilot", "Type": "Episode", "SeriesId": "58", "SeriesName": "Show"}]

    def answer(request):
        if request.url.path == "/Users/ann/Items" and request.url.params.get("Filters") == "IsPlayed":
            items = [item | {"UserData": played(0.1)} for item in hidden]
            return httpx.Response(200, json={"Items": items, "TotalRecordCount": 2})
        return complete(request)

    north.answer = answer
    async with start("North") as admin:
        await synced("ann")
        assert set(await listed(admin)) == {"Other"}


async def test_a_play_under_the_same_id_counts_unless_it_is_older_than_the_file(embys, start):  # noqa: F811
    embys["North"].items = [movie("1", "Fight Club", added=4), movie("2", "New under an old ID", added=2)]
    async with start("North") as admin:
        await synced("ann")
        await add_play("1", 0.1, item_name="fight.club.1999", year=None)
        await add_play("2", 5, item_name="Something else", year=1980)
        # Emby had another title under these IDs
        await get_db().executemany("INSERT OR REPLACE INTO movie_identity VALUES (?, ?, ?, ?, ?, 'none', '', 0)", [
            ("1", "fight.club.1999", 0, "item:1:fight.club.1999:0", "1"),
            ("2", "Something else", 1980, "item:2:Something else:1980", "2")])
        await get_db().commit()
        found = await listed(admin)
        assert set(found) == {"New under an old ID"}
        assert f"Never played, added {month(2)}" in found["New under an old ID"]


async def test_a_play_counts_on_the_other_server_too_if_emby_knows_less_there(embys, start):  # noqa: F811
    embys["North"].items = [movie("1", "Film", tmdb="5"), *series("5", "Show", ("51", GB, 6))]
    embys["South"].items = [
        movie("2", "Film"), *series("6", "Show", ("61", GB, 6), year=None), movie("3", "Film", year=1980)]
    embys["North"].user_data["ann"] = {"1": played(0.1), "51": played(0.1)}
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        assert [(name, "1980" in row) for name, row in (await listed(admin)).items()] == [("Film", True)]


async def test_a_title_that_is_playing_was_just_played(embys, start):  # noqa: F811
    embys["North"].items = [movie("42", "Film North"), movie("43", "Another")]
    embys["North"].is_playing = True
    async with start("North") as admin:
        await streaming(admin, "Film North")
        await get_db().execute("DELETE FROM history")
        await get_db().commit()
        assert set(await listed(admin)) == {"Another"}


async def test_sizes(embys, start):  # noqa: F811
    versions = [source("a", 40 * GB), source("b", 10 * GB)]
    embys["North"].items = [
        # Emby can list each version with the files of all
        movie("1", "Two versions", tmdb="5", added=5, sources=versions),
        movie("2", "Two versions", tmdb="5", added=2, sources=versions),
        movie("3", "No size", size=None),
        *series("5", "Show", ("51", 3 * GB, 6), ("52", 4 * GB, 6)),
        *series("6", "Half known", ("61", 2 * GB, 6), ("62", None, 6)),
        *series("7", "No files"),
        # Emby knows of this episode, but there is no file
        {"Id": "53", "Name": "Missing", "Type": "Episode", "SeriesId": "5", "LocationType": "Virtual", "DateCreated": ago(0)},
        {"Id": "9", "Name": "Song", "Type": "Audio"},
    ]
    async with start("North") as admin:
        await synced("ann")
        await identified("1", "2")
        page = await ask(admin)
        found = rows(page)
        assert list(found) == ["Two versions", "Show", "Half known", "No size"]  # the largest first
        assert "50.0 GB" in found["Two versions"] and f"added {month(2)}" in found["Two versions"]
        assert "7.0 GB" in found["Show"]
        assert "2.0 GB + unknown" in found["Half known"]
        assert found["No size"].endswith("Unknown")
        assert "4 titles · 59.0 GB + unknown" in page
        page = await ask(admin, "page_size=1&page=2")
        assert list(rows(page)) == ["Show"] and "4 titles · 59.0 GB" in page
        assert "1 title · 7.0 GB" in await ask(admin, "search=SHOW")


async def test_titles_lead_to_emby(embys, start):  # noqa: F811
    embys["South"].items = [movie("8", "Film")]
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        page = unescape(await ask(admin, "search=Film"))
        assert 'href="http://localhost:8097/web/index.html#!/item?id=8&serverId=South"' in page


async def test_library_filter(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [movie("1", "Here"), movie("2", "Elsewhere")]
    answer = north.answer

    def in_library(request):
        if request.url.params.get("ParentId"):
            return httpx.Response(200, json={"Items": north.items[:1], "TotalRecordCount": 1})
        return answer(request)

    north.answer = in_library
    async with start("North") as admin:
        await synced("ann")
        assert set(await listed(admin)) == {"Here", "Elsewhere"}
        assert set(await listed(admin, "library_id=3")) == {"Here"}


@pytest.fixture
def shared(embys):  # noqa: F811
    """A movie and a series on both, and a movie that only South has."""
    embys["North"].items = [
        movie("42", "Film", 4 * GB, tmdb="5"), *series("60", "Show", ("70", GB, 6))]
    embys["South"].items = [
        movie("43", "Film", 2 * GB, tmdb="5"), *series("61", "Show", ("71", GB, 5)), movie("44", "Only South", tmdb="7")]
    return embys


async def test_all_servers_or_one(shared, start):  # noqa: F811
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        found = await listed(admin)
        assert list(found) == ["Film", "Show", "Only South"]
        assert "Cinema North 4.0 GB Cinema South 2.0 GB" in found["Film"]
        assert f"added {month(5)}" in found["Show"]

        await add_play("42", 0.1)
        shared["North"].user_data["ann"] = {"70": played(0.1)}
        assert set(await listed(admin)) == {"Only South"}
        await choose(admin, "Cinema South")
        found = await listed(admin)
        assert set(found) == {"Film", "Show", "Only South"}
        assert "2.0 GB" in found["Film"] and "Cinema" not in found["Film"]
        await choose(admin, "Cinema North")
        assert await listed(admin) == {}


async def test_nothing_is_listed_of_a_server_with_an_incomplete_answer(shared, start):  # noqa: F811
    south = shared["South"]
    complete = south.answer
    problems = {
        "/Users/sam/Items": lambda r: httpx.Response(500),  # the played status of one user
        "/Items": lambda r: httpx.Response(200, json=(a := complete(r).json()) | {"TotalRecordCount": a["TotalRecordCount"] + 1}),
        "/Users": lambda r: httpx.Response(200, json=[]),  # nobody whose played status could be asked for
    }
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await identified("42", "s2-43")
        for path, problem in problems.items():
            south.answer = lambda r: (problem if r.url.path == path else complete)(r)
            page = await ask(admin)
            assert set(rows(page)) == {"Film", "Show"} and "Only South" not in page, path
            assert "2.0 GB" not in page and "Cinema South is not included." in page, path
            await choose(admin, "Cinema South")
            page = await ask(admin)
            assert not rows(page) and "Emby " in page, path
            await choose(admin, "All servers")
        south.answer = complete
        assert "Only South" in await ask(admin)


async def test_a_server_that_was_never_reached_is_named(shared, start):  # noqa: F811
    shared["South"].is_down = True
    async with start("North", "South") as admin:
        await synced("ann")
        page = await ask(admin)
        assert set(rows(page)) == {"Film", "Show"}
        assert "http://localhost:8097 is not included. Emby could not be reached." in page
        assert "only played there" in page


async def test_the_page_does_not_wait_for_a_slow_emby(shared, start, monkeypatch):  # noqa: F811
    async with start("North") as admin:
        await synced("ann")
        monkeypatch.setattr(cleanup, "WAIT_SECONDS", 0)
        page = await ask(admin)
        assert not rows(page) and 'hx-get="/api/cleanup-table"' in page
        assert '"page": 3' in await ask(admin, "page=3")
        monkeypatch.setattr(cleanup, "WAIT_SECONDS", 5)
        assert set(await listed(admin)) == {"Film", "Show"}


async def test_only_admins_have_cleanup(shared, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as ben:
        await synced("ann", "s2-ben")
        await libraries_synced()
        await enable(admin, "s2-ben")
        assert await sign_in(ben, "ben", "South-ben") == "/"

        page = (await admin.get("/cleanup")).text
        assert 'href="/cleanup"' in page and 'href="/unwatched"' not in page
        assert "Movies North" in page and "Movies South" in page
        for path in ("/unwatched", "/series/unwatched"):
            answer = await admin.get(f"{path}?library_id=3&search=a%26b")
            assert (answer.status_code, answer.headers["location"]) == (302, "/cleanup?library_id=3&search=a%26b")

        page = (await ben.get("/unwatched")).text
        assert 'href="/unwatched"' in page and "/cleanup" not in page
        for path in ("/cleanup", "/api/cleanup-table"):
            assert (await ben.get(path)).status_code == 403
        assert "Size" not in (await ben.get("/api/unwatched")).text


async def test_says_why_the_list_is_empty(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [movie("1", "Just added", added=0.1)]
    async with start("North") as admin:
        await synced("ann")
        assert "Every title was played or added in the last 6 months." in await ask(admin, "unused_for=6")
        assert "last played more than 2 years ago" in await ask(admin, "unused_for=24&plays=played")
        assert "added more than 1 year ago and never played" in await ask(admin, "plays=never")
        assert "For every played title, Emby knows when that was." in await ask(admin, "plays=unknown")
        searched = await ask(admin, "search=nothing")
        assert "No titles found" in searched and "Every title" not in searched

        north.user_data["sam"] = {"1": played()}
        page = await ask(admin, "plays=unknown")
        assert "Emby has these marked as played, but not when." in page and list(rows(page)) == ["Just added"]


async def test_sorts_both_ways_and_filters_by_type(embys, start):  # noqa: F811
    north = embys["North"]
    north.items = [
        movie("1", "Apollo", size=2 * GB, added=2), movie("2", "Brazil", size=GB, added=4),
        *series("3", "Cosmos", ("31", 3 * GB, 3)),
    ]
    async with start("North") as admin:
        await synced("ann")
        for sort, names in (("name", "Apollo Brazil Cosmos"), ("unused", "Brazil Cosmos Apollo"), ("size", "Brazil Apollo Cosmos")):
            ascending = names.split()
            assert list(await listed(admin, f"sort={sort}_asc")) == ascending
            assert list(await listed(admin, f"sort={sort}_desc")) == ascending[::-1]
        assert list(await listed(admin, "kind=Series")) == ["Cosmos"]
        assert list(await listed(admin, "kind=Movie")) == ["Apollo", "Brazil"]

        page = await ask(admin, "sort=size_desc")  # a click turns the order around, or begins with the useful one
        assert re.findall(r'data-sort="(\w+)"', page) == ["name_asc", "unused_asc", "size_asc"]
        assert page.count("aria-sort") == 1 and 'aria-sort="descending"' in page
