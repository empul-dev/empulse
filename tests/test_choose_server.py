"""One server chosen in the navigation, on a running Empulse."""

import re
from html import unescape

import pytest

from empulse.database import get_db
from empulse.db import servers as servers_db
from empulse.web.rate_limit import api_limiter
from tests import test_own_data_only as own_data, test_same_title
from tests.test_access_per_server import PUBLIC, SECRETS, libraries_synced, two  # noqa: F401
from tests.test_login_per_server import another_browser, embys, enable, sign_in  # noqa: F401
from tests.test_same_title import identified, movie, series
from tests.test_server_outages import cinemas, start, streaming, synced, until  # noqa: F401

SELECTOR = re.compile(r'<select name="(\w+)" class="filter-select" aria-label="Server".*?</select>', re.S)
PAGES = "/", "/history", "/graphs", "/users", "/libraries", "/libraries/Movie", "/unwatched"
SINGLE_PAGES = "/settings", "/users/ann", "/users/ann/review", "/reviews", "/item/42", "/item/60?type=series&name=Show"
# These always tell about everything, or about the one thing in their address
NOT_NARROWED = (
    *PUBLIC, "/login", "/settings", "/reviews", "/users/", "/item/", "/api/img/", "/api/users/", "/api/charts/user/",
    "/api/history-detail/", "/api/playback-import/", "/api/backup", "/api/play-time", "/api/linked-users",
)


async def add_plays():
    """A movie and an episode by Ann on North, and the same titles by Ben on South."""
    await test_same_title.add_plays()
    await servers_db.assign_plays(get_db())  # as after every sync of the users


def choices(page: str) -> dict[str, str]:
    """What the selector of a page offers, by name."""
    found = SELECTOR.search(page)
    options = re.findall(r'<option value="(\d*)"[^>]*>([^<]+)</option>', found[0]) if found else []
    return {unescape(name): value for value, name in options}


def chosen(page: str) -> str:
    return re.search(r"<option[^>]* selected>([^<]+)<", SELECTOR.search(page)[0])[1]


async def choose(browser, name: str) -> None:
    number = choices((await browser.get("/")).text)[name]
    answer = await browser.put("/api/chosen-server", params={"server": number} if number else None)
    assert answer.status_code == 200


async def test_the_choice_is_remembered_and_shown_on_every_page(two):  # noqa: F811
    async with two() as (admin, _):
        for page in PAGES:
            text = (await admin.get(page)).text
            assert list(choices(text)) == ["All servers", "Cinema North", "Cinema South"], page
            assert chosen(text) == "All servers", page
        assert "import-panel" in (await admin.get("/")).text
        await choose(admin, "Cinema South")
        for page in PAGES:
            assert chosen((await admin.get(page)).text) == "Cinema South", page
        assert "import-panel" not in (await admin.get("/")).text  # it is about the first server
        for page in SINGLE_PAGES:
            answer = await admin.get(page)
            assert answer.status_code == 200 and not SELECTOR.search(answer.text), page


@pytest.mark.parametrize("name, other, item", [("South", "North", "s2-43"), ("North", "South", "42")])
async def test_every_answer_is_only_about_the_chosen_server(embys, two, monkeypatch, name, other, item):  # noqa: F811
    monkeypatch.setattr(api_limiter, "limit", 100_000)
    for key, values in {
        "user_id": ["ann", "s2-ben"], "item_id": ["42", "s2-43"], "history_id": ["1", "2"],
        "session_key": ["ann_d_42"], "play_id": ["1"],
    }.items():
        monkeypatch.setitem(own_data.PATH_VALUES, key, values)
    monkeypatch.setitem(own_data.QUERY_VALUES, "library_id", [None, "3", "s2-3"])
    monkeypatch.setitem(own_data.QUERY_VALUES, "user_id", [None, "ann", "s2-ben"])
    for emby in embys.values():
        emby.is_playing = True
    async with two() as (admin, _):
        await identified("42", "s2-43")
        await libraries_synced()
        await streaming(admin, "Film North", "Film South")
        await add_plays()
        urls = [url for url in own_data.urls(admin.app) if not url.startswith(NOT_NARROWED)]

        async def ask_all():
            return {url: SELECTOR.sub("", (await admin.get(url)).text) for url in urls}

        everything = await ask_all()  # fills every cache
        await choose(admin, f"Cinema {name}")
        for url, text in (await ask_all()).items():
            found = [secret for secret in SECRETS[other] if re.search(secret, text) and not re.search(secret, url)]
            assert not found, f"{url} names {found}"
            if url.startswith("/api/export/history") and "?" not in url:
                assert len(text.splitlines()) == 1 + 3, "the stream and two plays"
        seen = " ".join(everything.values())
        assert all(re.search(secret, seen) for secret in SECRETS[other] if "from" not in secret), "Would not be noticed"
        assert f"/item/{item}" in (await admin.get("/api/stats-cards")).text
        assert (await admin.get("/api/charts/plays-by-type?days=365")).json() != []

        await choose(admin, "All servers")
        for url in ("/api/export/history", "/libraries", "/users"):
            assert SELECTOR.sub("", (await admin.get(url)).text).count("s2-") == everything[url].count("s2-"), url


async def test_pages_of_one_title_or_user_ignore_the_choice(two):  # noqa: F811
    async with two() as (admin, _):
        await identified("42", "s2-43")
        await add_plays()
        await choose(admin, "Cinema South")
        assert '<span class="stat-big accent">2</span>' in (await admin.get("/item/42")).text
        assert (await admin.get("/api/img/42?w=300")).text == "North"
        assert "Film" in (await admin.get("/users/ann")).text
        assert (await admin.get("/api/users/ann/review?year=2026")).json()["server_name"] == "Cinema North"


async def test_a_choice_never_shows_more(two, embys):  # noqa: F811
    async with two() as (admin, ben):
        await add_plays()
        await libraries_synced()
        north = choices((await admin.get("/")).text)["Cinema North"]
        before = (await ben.get("/api/export/history")).text
        for value in (north, "2", "99", "x", "-1", "1 OR 1=1"):
            ben.cookies.set("empulse_server", value)
            assert (await ben.get("/api/export/history")).text == before
            for page in ("/", "/libraries"):
                text = (await ben.get(page)).text
                assert not SELECTOR.search(text) and "North" not in text


@pytest.mark.parametrize("value", ["99", "x", "", "01"])
async def test_an_unknown_choice_means_all_servers(two, value):  # noqa: F811
    async with two() as (admin, _):
        await add_plays()
        admin.cookies.set("empulse_server", value)
        assert chosen((await admin.get("/history")).text) == "All servers"
        rows = (await admin.get("/api/export/history")).text
        assert "ann" in rows and "s2-ben" in rows


async def test_with_one_server_there_is_nothing_to_choose(embys, start):  # noqa: F811
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await add_plays()
        south = choices((await admin.get("/")).text)["Cinema South"]
    async with start("North") as admin:
        admin.cookies.set("empulse_server", south)  # gone from the config
        for page in PAGES:
            assert not SELECTOR.search((await admin.get(page)).text), page
        assert "ann" in (await admin.get("/api/export/history")).text


async def test_a_server_that_is_down_can_still_be_chosen(embys, start):  # noqa: F811
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await add_plays()
    embys["South"].is_down = True  # also at the start, when its address does not tell yet which one it is
    async with start("North", "South") as admin:
        await synced("ann")
        await choose(admin, "Cinema South")
        rows = (await admin.get("/api/export/history")).text
        assert "ben" in rows and "ann" not in rows
        assert "from North" not in (await admin.get("/api/unwatched-table")).text
        assert "/item/" not in (await admin.get("/api/recently-added")).text


async def test_libraries_and_users_name_their_server(two):  # noqa: F811
    async with two() as (admin, _):
        await libraries_synced()

        def headings(page):
            return re.findall(r"<h3[^>]*>([^<]+)</h3>", page)

        assert headings((await admin.get("/libraries")).text) == ["Cinema North", "Cinema South"]
        assert '<optgroup label="Cinema South">' in (await admin.get("/unwatched")).text
        users = (await admin.get("/users")).text
        assert "<th>Server</th>" in users and "<td>Cinema South</td>" in users
        await choose(admin, "Cinema South")
        assert headings((await admin.get("/libraries")).text) == []
        assert "<optgroup" not in (await admin.get("/unwatched")).text
        assert "<th>Server</th>" not in (await admin.get("/users")).text


async def test_unwatched_means_nowhere_or_not_on_the_chosen_server(embys, two):  # noqa: F811
    embys["North"].items = [
        movie("42", "5", ""), movie("50", "7", "", name="Only seen North"), series("60", "Show", ""), series("62", "New", "")]
    embys["South"].items = [
        movie("43", "5", ""), movie("51", "7", "", name="Only seen North"), series("61", "Show", ""), series("63", "New", "")]
    async with two() as (admin, _):
        async def titles():
            return [item["name"] for item in (await admin.get("/api/unwatched")).json()["items"]]

        async def is_identified():
            return "Only seen North" not in await titles()

        await synced("ann", "s2-ben")
        await test_same_title.add_play("50", "ann", 1, item_name="Only seen North")
        await test_same_title.add_play(
            "s2-71", "s2-ben", 2, item_type="Episode", item_name="Pilot", series_name="Show", series_id="s2-61")
        await servers_db.assign_plays(get_db())
        await until(is_identified)
        assert await titles() == ["Film", "New"]
        await choose(admin, "Cinema North")
        assert await titles() == ["Film", "New", "Show"]
        await choose(admin, "Cinema South")
        assert await titles() == ["Film", "New", "Only seen North"]


async def test_music_heard_on_one_server_is_not_unwatched_for_all(embys, two):  # noqa: F811
    for name, item_id in (("North", "80"), ("South", "81")):
        embys[name].items = [{"Id": item_id, "Name": "Song", "Type": "Audio", "ProductionYear": 2020}]
    async with two() as (admin, _):
        await test_same_title.add_play("80", "ann", 1, item_type="Audio", item_name="Song")
        await servers_db.assign_plays(get_db())
        assert (await admin.get("/api/unwatched")).json()["items"] == []
        await choose(admin, "Cinema South")
        assert [item["item_id"] for item in (await admin.get("/api/unwatched")).json()["items"]] == ["s2-81"]


async def test_music_is_the_same_only_with_its_year(embys, two):  # noqa: F811
    """A title alone says little about a song, and nothing about a movie."""
    embys["North"].items = [{"Id": "80", "Name": "Intro", "Type": "Audio", "ProductionYear": 2020}]
    embys["South"].items = [
        {"Id": "81", "Name": "Intro", "Type": "Audio", "ProductionYear": 1999},
        {"Id": "82", "Name": "Intro", "Type": "Audio"},
        {"Id": "83", "Name": "Film", "Type": "Audio", "ProductionYear": 2020},
        {"Id": "84", "Name": "Show", "Type": "Audio", "ProductionYear": 2020},
    ]
    async with two() as (admin, _):
        await add_plays()
        await test_same_title.add_play("80", "ann", 5, item_type="Audio", item_name="Intro")
        await servers_db.assign_plays(get_db())
        items = (await admin.get("/api/unwatched")).json()["items"]
        assert {item["item_id"] for item in items} == {"s2-81", "s2-82", "s2-83", "s2-84"}


async def test_with_one_server_a_song_is_not_watched_because_a_movie_was(embys, start):  # noqa: F811
    embys["North"].items = [{"Id": "83", "Name": "Film", "Type": "Audio", "ProductionYear": 2020}]
    async with start("North") as admin:
        await synced("ann")
        await test_same_title.add_play("42", "ann", 1)
        assert [item["item_id"] for item in (await admin.get("/api/unwatched")).json()["items"]] == ["83"]


async def unwatched_ids(admin):
    return {item["item_id"] for item in (await admin.get("/api/unwatched")).json()["items"]}


async def test_unwatched_tells_names_in_any_script_apart(embys, start):  # noqa: F811
    names = "進撃の巨人", "鬼滅の刃", "Тьма", "कि", "की", "!!!", "???", "Dark", "Pokémon", "❤\ufe0f", "☀\ufe0f"
    embys["North"].items = [series(str(60 + n), name, "") for n, name in enumerate(names)]
    async with start("North") as admin:
        await synced("ann")
        assert len(await unwatched_ids(admin)) == len(names)
        for day, name in enumerate(("進撃の巨人", "कि", "!!!", "Poke\u0301mon", "❤\ufe0f"), 1):  # imported again, so only the names match
            await test_same_title.add_play(
                "70", "ann", day, item_type="Episode", item_name="Pilot", series_name=name, series_id="1")
        assert await unwatched_ids(admin) == {"61", "62", "64", "66", "67", "70"}


async def test_with_one_server_a_remake_is_unwatched(embys, start):  # noqa: F811
    embys["North"].items = [
        movie("50", "1", "", name="Dune") | {"ProductionYear": 1984}, movie("51", "2", "", name="Dune") | {"ProductionYear": 2021},
        movie("52", "3", "", name="Solaris"), movie("53", "4", "", name="Alien") | {"ProductionYear": None},
    ]
    async with start("North") as admin:
        await synced("ann")
        await test_same_title.add_play("1", "ann", 1, item_name="Dune", year=1984)
        assert await unwatched_ids(admin) == {"51", "52", "53"}
        # Without a year on one side, the title has to do
        await test_same_title.add_play("2", "ann", 2, item_name="Solaris", year=None)
        await test_same_title.add_play("3", "ann", 3, item_name="Alien", year=1979)
        assert await unwatched_ids(admin) == {"51"}


async def test_only_choosing_sets_the_cookie(two):  # noqa: F811
    """A page that was under way meanwhile must not bring the earlier choice back."""
    async with two() as (admin, ben):
        south = choices((await admin.get("/")).text)["Cinema South"]
        cookie = (await admin.put(f"/api/chosen-server?server={south}")).headers["set-cookie"]
        assert f"empulse_server={south};" in cookie and "Max-Age=31536000" in cookie
        assert "httponly" not in cookie.lower()  # app.js compares it with what the page shows
        for page in PAGES:
            assert "set-cookie" not in (await admin.get(page)).headers, page
        assert "Max-Age=0" in (await admin.put("/api/chosen-server")).headers["set-cookie"]
        assert chosen((await admin.get("/")).text) == "All servers"
        assert (await ben.put(f"/api/chosen-server?server={south}")).status_code == 403


async def test_a_normal_user_sees_no_server_headings(two):  # noqa: F811
    async with two() as (_, ben):
        await libraries_synced()
        page = (await ben.get("/libraries")).text
        assert "Movies South" in page and "<h3" not in page
        page = (await ben.get("/unwatched")).text
        assert "Movies South" in page and "<optgroup" not in page


@pytest.mark.parametrize("is_down", [False, True])
async def test_servers_with_equal_names_can_be_told_apart(embys, start, is_down):  # noqa: F811
    embys["South"].name = "North"
    async with start("North", "South") as admin:
        await synced("ann", "s2-ben")
        await libraries_synced()
    embys["South"].is_down = is_down
    async with start("North", "South") as admin:
        both = ["Cinema North (1)", "Cinema North (2)"]
        assert list(choices((await admin.get("/")).text)) == ["All servers", *both]
        assert re.findall(r"<h3[^>]*>([^<]+)</h3>", (await admin.get("/libraries")).text) == both
        assert "<td>Cinema North (2)</td>" in (await admin.get("/users")).text


async def test_equal_names_have_the_same_number_everywhere(embys, start):  # noqa: F811
    embys["South"].name = "North"
    async with start("North", "South"):
        await synced("ann", "s2-ben")
    async with start("South", "North") as admin, another_browser(admin.app) as browser:  # another order in the config
        await synced("ann", "s2-ben")
        settings = (await admin.get("/settings")).text
        assert re.findall(r"<td>(Cinema[^<]*)</td>", settings) == ["Cinema North (2)", "Cinema North (1)"]
        offered = re.findall(r"<option[^>]*>(Cinema[^<]*)</option>", (await browser.get("/login")).text)
        assert offered == ["Cinema North (2)", "Cinema North (1)"]
