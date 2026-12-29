"""Which language and formats someone gets: their own choice, the display default, or what fits their browser."""

import json
import re

import pytest

from empulse.database import get_db
from empulse.db import users as users_db
from empulse.web.auth import COOKIE_NAME
from tests.test_access_per_server import two  # noqa: F401
from tests.test_linked_users_access import add_plays_of_sam, link, unlink
from tests.test_login_per_server import another_browser, embys, enable, sign_in  # noqa: F401
from tests.test_server_outages import cinemas, start, synced  # noqa: F401
from tests.test_web import _create_viewer_session, client  # noqa: F401

NEUTRAL = ("YYYY-MM-DD", "24h", "monday")
GERMAN = ("DD.MM.YYYY", "24h", "monday")
AMERICAN = ("MM/DD/YYYY", "12h", "sunday")
BRITISH = ("DD/MM/YYYY", "24h", "monday")
CHROME_DE = "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7"
CHROME_FR = "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7"


async def shown(browser, accept_language="en", path="/") -> tuple[str, tuple]:
    """The language of a page, and the formats its scripts get."""
    page = (await browser.get(path, headers={"Accept-Language": accept_language})).text
    formats = json.loads(re.search(r"EMPULSE_DISPLAY=(\{.*?\});", page)[1])
    return re.search(r'<html lang="(\w+)"', page)[1], tuple(formats[name] for name in ("date_format", "time_format", "week_start"))


async def save_default(admin, date_format="auto", time_format="auto", week_start="auto", timezone="UTC"):
    answer = await admin.post("/api/display-settings", json={
        "date_format": date_format, "time_format": time_format, "week_start": week_start, "timezone": timezone})
    assert answer.status_code == 200


@pytest.mark.parametrize("header, expected", [
    ("de-DE", ("de", GERMAN)), (CHROME_DE, ("de", GERMAN)), ("de", ("de", GERMAN)), ("de-AT,de;q=0.9", ("de", GERMAN)),
    ("en-US,en;q=0.9", ("en", AMERICAN)), ("en-GB,en-US;q=0.9,en;q=0.8", ("en", BRITISH)),
    ("en", ("en", NEUTRAL)), ("fr", ("en", NEUTRAL)), (CHROME_FR, ("en", NEUTRAL)), ("", ("en", NEUTRAL)),
    ("en-CA", ("en", ("YYYY-MM-DD", "12h", "sunday"))), ("en-XX", ("en", NEUTRAL)), ("de-US", ("de", GERMAN)),
    ("en-../../x", ("en", NEUTRAL)),
])
async def test_automatic_fits_the_language_and_region_of_the_browser(client, header, expected):  # noqa: F811
    await save_default(client)
    assert await shown(client, header) == expected


async def test_nobody_has_saved_anything(client):  # noqa: F811
    assert (await shown(client, "en-US"))[1] == AMERICAN


async def test_a_fixed_default_stays_fixed_whatever_the_language(client):  # noqa: F811
    await save_default(client, *BRITISH)
    for header in ("de-DE", "en-US", "fr"):
        assert (await shown(client, header))[1] == BRITISH


async def test_each_default_can_be_automatic_on_its_own(client):  # noqa: F811
    await save_default(client, date_format="YYYY-MM-DD")
    assert (await shown(client, "en-US"))[1] == ("YYYY-MM-DD", "12h", "sunday")


async def test_the_settings_show_the_default_and_not_the_formats_of_the_admin(client):  # noqa: F811
    def selected(page):
        return re.findall(r'<select id="ds-(?!timezone).*?<option value="([^"]*)" selected', page, re.S)

    await save_default(client, date_format="DD/MM/YYYY")
    assert selected((await client.get("/settings", headers={"Accept-Language": "en-US"})).text) == ["DD/MM/YYYY", "auto", "auto"]


async def choose(browser, language="", date_format="", time_format="", week_start=""):
    answer = await browser.put("/api/display-choice", json={
        "language": language, "date_format": date_format, "time_format": time_format, "week_start": week_start})
    assert answer.status_code == 200
    return answer


async def test_an_own_choice_comes_before_the_default_and_can_be_taken_back(two):  # noqa: F811
    async with two() as (admin, ben):
        await save_default(admin, *BRITISH)
        await choose(ben, "de", "MM/DD/YYYY", "12h", "sunday")
        assert await shown(ben) == ("de", AMERICAN)
        await choose(ben, "de", date_format="YYYY-MM-DD")
        assert await shown(ben) == ("de", NEUTRAL)
        await choose(ben)
        assert await shown(ben) == ("en", BRITISH)


async def test_automatic_formats_follow_the_chosen_language(two):  # noqa: F811
    async with two() as (_, ben):
        await choose(ben, "de")
        assert await shown(ben, "en-US") == ("de", GERMAN)
        await choose(ben, "en")
        assert await shown(ben, CHROME_DE) == ("en", NEUTRAL)
        assert await shown(ben, "en-US") == ("en", AMERICAN)


async def test_users_with_different_choices_ask_for_the_same_in_turn(two):  # noqa: F811
    """Each gets their own formats, however often, also in what loads later. Raw dates and exports stay as they are."""
    pages = ("/history", "/api/history-table", "/users/sam", "/api/history-detail/5", "/api/charts/plays-by-date?days=30",
             "/diary", "/api/users/sam/diary", "/api/export/history")
    async with two() as (admin, _), another_browser(admin.app) as sam, another_browser(admin.app) as ann:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await sign_in(sam, "sam", "North-sam")
        await sign_in(ann, "ann", "North-ann")
        await add_plays_of_sam()
        await choose(sam, "en", *AMERICAN)
        await choose(ann, "de", *GERMAN)

        async def ask(browser):
            answers = {url: (await browser.get(url)).text for url in pages}
            return {url: re.sub(r'<dialog.*?</dialog>|nonce="[^"]*"', "", text, flags=re.S) for url, text in answers.items()}

        in_american, in_german = await ask(sam), await ask(ann)
        for _ in range(2):
            for browser, before in ((sam, in_american), (ann, in_german)):
                again = await ask(browser)
                for url in pages:
                    assert again[url] == before[url], url
        for url in ("/api/history-table", "/users/sam", "/api/history-detail/5"):
            assert re.search(r"\d\d/\d\d/20\d\d", in_american[url]) and not re.search(r"\d\d\.\d\d\.20\d\d", in_american[url]), url
            assert re.search(r"\d\d\.\d\d\.20\d\d", in_german[url]) and not re.search(r"\d\d/\d\d/20\d\d", in_german[url]), url
        for url in pages[-2:]:
            assert re.search(r"20\d\d-\d\d-\d\d", in_german[url]) and not re.search(r"\d\d\.\d\d\.20\d\d", in_german[url]), url
        assert in_american["/api/users/sam/diary"] == in_german["/api/users/sam/diary"]


async def test_days_from_emby_have_the_own_format_too(client, monkeypatch):  # noqa: F811
    """They have no time, so the display timezone must not move them to the day before."""
    async def items(*_, **__):
        found = [{"name": "Dune", "link": "/item/1", "year": 2021, "premiere_date": "2021-09-15", "date_created": "2026-01-31", "overview": ""},
                 {"name": "Heat", "link": "/item/2", "year": None, "premiere_date": "", "date_created": "", "overview": ""}]
        return {"items": found, "total": 2, "shown": 2, "page": 1, "total_pages": 1, "search": "", "available": True, "error": "",
                "scope_label": "", "empty_label": "", "sort": "name_asc", "library_id": "", "page_size": 48}

    class Emby:
        base_url = "http://emby"

        async def get_item(self, item_id):
            return {"Id": item_id, "Name": "Dune", "Type": "Movie", "PremiereDate": "2021-09-15T00:00:00.0000000Z"}

    monkeypatch.setattr("empulse.web.api.fetch_unwatched_items", items)
    client._test_app.state.emby_client = Emby()
    await save_default(client, *BRITISH, timezone="America/New_York")
    alice = await _create_viewer_session(client._test_db, "alice-id", "Alice")
    assert "Aired <strong>15/09/2021</strong>" in (await client.get("/item/1")).text
    client.cookies.set(COOKIE_NAME, alice)
    table = (await client.get("/api/unwatched-table")).text
    assert "<td>15/09/2021</td>" in table and "<td>31/01/2026</td>" in table and table.count("<td>—</td>") == 3


async def test_the_choice_counts_in_every_browser_and_for_nobody_else_there(two):  # noqa: F811
    async with two() as (admin, ben), another_browser(admin.app) as shared:
        await enable(admin, "sam")
        await choose(ben, "de", *AMERICAN)
        assert '<html lang="en"' in (await shared.get("/login")).text
        await sign_in(shared, "ben", "South-ben")
        assert await shown(shared) == ("de", AMERICAN)
        await shared.post("/logout")
        assert '<html lang="de"' in (await shared.get("/login")).text, "the language last used here"

        await sign_in(shared, "sam", "North-sam")
        assert await shown(shared) == ("en", NEUTRAL)
        await shared.post("/logout")
        assert '<html lang="en"' in (await shared.get("/login")).text

        await sign_in(shared, "ben", "South-ben")
        await shared.post("/logout")
        await shared.post("/login", data={"password": "admin"})
        assert await shown(shared) == ("en", NEUTRAL), "nor does the local admin get it"


async def test_the_choice_of_the_local_admin_stays_in_the_browser(two):  # noqa: F811
    async with two() as (admin, ben), another_browser(admin.app) as other:
        await choose(admin, "de", "DD/MM/YYYY", "12h", "sunday")
        assert await shown(admin) == ("de", ("DD/MM/YYYY", "12h", "sunday"))
        await admin.post("/logout")
        await admin.post("/login", data={"password": "admin"})
        assert await shown(admin) == ("de", ("DD/MM/YYYY", "12h", "sunday"))
        await other.post("/login", data={"password": "admin"})
        for browser in (ben, other):
            assert await shown(browser) == ("en", NEUTRAL)


@pytest.mark.parametrize("cookie, expected", [
    ("de|DD/MM/YYYY|12h|sunday", ("de", ("DD/MM/YYYY", "12h", "sunday"))),
    ("xx|</script>|12h|friday", ("en", ("YYYY-MM-DD", "12h", "monday"))), ("|||", ("en", NEUTRAL)), ("nonsense", ("en", NEUTRAL)),
    ("de|a|b|c|d|e", ("de", GERMAN)),
])
async def test_invalid_values_from_the_browser_are_ignored(client, cookie, expected):  # noqa: F811
    client.cookies.set("empulse_local_choice", cookie)
    assert await shown(client) == expected


async def test_nobody_can_change_the_choice_of_someone_else(two):  # noqa: F811
    async with two() as (admin, ben), another_browser(admin.app) as ann:
        await sign_in(ann, "ann", "North-ann")
        german = {"language": "de", "date_format": "DD.MM.YYYY", "time_format": "24h", "week_start": "monday"}
        for browser in (admin, ann):
            for extra in ({"user_id": "s2-ben"}, {"emby_user_id": "s2-ben"}):
                assert (await browser.put("/api/display-choice?user_id=s2-ben", json={**german, **extra})).status_code == 200
        assert await shown(ben) == ("en", NEUTRAL)
        await choose(ben, "de", *AMERICAN)
        assert await shown(ann) == ("de", GERMAN)


@pytest.mark.parametrize("wrong", [
    {"language": "xx"}, {"date_format": "YYYY"}, {"date_format": "auto"}, {"time_format": "25h"}, {"week_start": "friday"},
    {"language": None}, {"language": ["de"]},
])
async def test_unknown_values_are_refused(two, wrong):  # noqa: F811
    async with two() as (_, ben):
        await choose(ben, "de", *AMERICAN)
        values = {"language": "en", "date_format": "", "time_format": "", "week_start": "", **wrong}
        assert (await ben.put("/api/display-choice", json=values)).status_code in (400, 422)
        assert (await ben.put("/api/display-choice", json={"language": "en"})).status_code == 422
        assert await shown(ben) == ("de", AMERICAN)


async def test_only_admins_change_the_default(two):  # noqa: F811
    async with two() as (_, ben):
        assert (await ben.post("/api/display-settings", json={"date_format": "MM/DD/YYYY"})).status_code == 403
        assert await shown(ben) == ("en", NEUTRAL)


async def test_an_error_page_has_the_language_of_the_user_too(two):  # noqa: F811
    async with two() as (_, ben):
        await choose(ben, "de")
        for url in ("/settings", "/users/ann", "/missing"):
            assert '<html lang="de"' in (await ben.get(url)).text


async def test_linked_users_keep_their_own_choices(two):  # noqa: F811
    async with two() as (admin, _), another_browser(admin.app) as north, another_browser(admin.app) as south:
        await synced("sam", "s2-sam")
        for user_id in ("sam", "s2-sam"):
            await enable(admin, user_id)
        await sign_in(north, "sam", "North-sam")
        await sign_in(south, "sam", "South-sam")
        await choose(north, "de", *BRITISH)
        await choose(south, "en", *AMERICAN)
        for change in (link(admin, "sam", "s2-sam"), unlink(admin, "sam")):
            await change
            assert (await shown(north), await shown(south)) == (("de", BRITISH), ("en", AMERICAN))


async def test_a_sync_and_another_login_keep_the_choice(two):  # noqa: F811
    async with two() as (admin, ben):
        await choose(ben, "de", *AMERICAN)
        user = {"emby_user_id": "s2-ben", "username": "Benjamin", "is_admin": 0, "thumb_url": None, "last_seen": None,
                "server_id": "South", "is_first_server": False}
        await users_db.upsert_user(get_db(), user)
        await sign_in(ben, "ben", "South-ben")
        assert await shown(ben) == ("de", AMERICAN)


async def test_the_dialog_names_what_one_gets_without_a_choice(two):  # noqa: F811
    async def options(browser, name, accept_language="de"):
        page = (await browser.get("/", headers={"Accept-Language": accept_language})).text
        select = re.search(rf'<select id="dc-{name}".*?</select>', page, re.S)[0]
        return re.findall(r"<option.*?>(.*?)</option>", select), re.findall(r"<option[^>]* selected>(.*?)</option>", select)

    async with two() as (admin, ben):
        await save_default(admin, date_format="DD/MM/YYYY")
        dates = ["2026-02-28", "28.02.2026", "28/02/2026", "02/28/2026"]
        assert await options(ben, "language") == (["Wie im Browser (Deutsch)", "English", "Deutsch"], [])
        assert await options(ben, "date_format", "en-US") == (["Default (28/02/2026)", *dates], [])
        assert await options(ben, "time_format", "en-US") == (["Default (2:30 PM)", "14:30", "2:30 PM"], [])
        await choose(ben, "en", *GERMAN)
        assert await options(ben, "language") == (["Same as the browser (Deutsch)", "English", "Deutsch"], ["English"])
        assert await options(ben, "date_format") == (["Default (28/02/2026)", *dates], ["28.02.2026"])
        assert (await options(ben, "week_start"))[0] == ["Default (Monday)", "Monday", "Sunday"]
