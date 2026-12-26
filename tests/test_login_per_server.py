"""Signing in to one of several servers, on a running Empulse."""

import json
import re
from contextlib import asynccontextmanager

import httpx
import pytest

from empulse.web.auth import login_limiter
from tests.test_same_title import Library, movie, series
from tests.test_server_outages import cinemas, start, synced, until  # noqa: F401


class Emby(Library):
    """A fake Emby that also checks passwords, which are "<server>-<user>"."""

    def __init__(self, name, *users, admins=(), items=()):
        super().__init__(name, *users, items=items)
        self.admins = admins
        self.passwords = []  # everything that was sent here

    def answer(self, request):
        if self.is_down:
            return super().answer(request)
        if request.url.path == "/Users":
            return httpx.Response(200, json=[self.user(user) for user in self.users])
        if request.url.path.startswith("/user_usage_stats"):
            return httpx.Response(404)
        if request.url.path != "/Users/AuthenticateByName":
            return super().answer(request)
        sent = json.loads(request.content)
        self.passwords.append(sent["Pw"])
        user = sent["Username"].lower()
        if user not in self.users or sent["Pw"] != f"{self.name}-{user}":
            return httpx.Response(401)
        return httpx.Response(200, json={"User": self.user(user)})

    def user(self, user):
        return {"Id": user, "Name": user.title(), "ServerId": self.id, "Policy": {"IsAdministrator": user in self.admins}}


@pytest.fixture
def embys(cinemas):  # noqa: F811
    """The same user names and item IDs on both."""
    cinemas["North"] = Emby("North", "ann", "sam", admins=("ann",), items=[
        movie("42", "5", "Film from North"), series("60", "Show", "Show from North")])
    cinemas["South"] = Emby("South", "ben", "sam", admins=("ben",), items=[
        movie("43", "5", "Film from South"), series("61", "Show", "Show from South")])
    login_limiter.__init__()
    yield cinemas
    login_limiter.__init__()


@asynccontextmanager
async def another_browser(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Origin": "http://test"}
    ) as browser:
        yield browser


async def choices(browser) -> dict[str, str]:
    """What the login page offers, by name."""
    page = (await browser.get("/login")).text
    return {name: key for key, name in re.findall(r'<option value="([^"]+)"[^>]*>([^<]+)</option>', page)}


async def sign_in(browser, server, username, password) -> str:
    key = (await choices(browser)).get(f"Cinema {server}", "") if server else ""
    answer = await browser.post("/login", data={"server": key, "username": username, "password": password})
    return answer.headers["location"]


async def enable(admin, user_id):
    assert (await admin.put(f"/api/users/{user_id}/enabled", json={"enabled": True})).status_code == 200


async def test_login_page_asks_for_the_server_from_two_on(embys, start):  # noqa: F811
    async with start("North", "South") as browser:
        assert list(await choices(browser)) == ["Cinema North", "Cinema South"]
    async with start("North") as browser:
        page = (await browser.get("/login")).text
        assert "<select" not in page and "Cinema" not in page


async def test_servers_that_are_down_or_have_equal_names_can_be_told_apart(embys, start):  # noqa: F811
    embys["South"].is_down = True
    async with start("North", "South") as browser:
        assert list(await choices(browser)) == ["Cinema North", "Server 2"]
    embys["South"].is_down = False
    embys["South"].name = "North"
    async with start("North", "South") as browser:
        assert list(await choices(browser)) == ["Cinema North (1)", "Cinema North (2)"]


async def test_password_is_sent_to_the_chosen_server_only(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "s2-sam")
        assert await sign_in(browser, "South", "Sam", "South-sam") == "/"
        assert 'href="/users/s2-sam"' in (await browser.get("/")).text
        assert (embys["North"].passwords, embys["South"].passwords) == ([], ["South-sam"])


@pytest.mark.parametrize("key", ["", "0", "from-before-a-restart"])
async def test_password_is_sent_nowhere_without_a_choice(embys, start, key):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        answer = await browser.post("/login", data={"server": key, "username": "ann", "password": "North-ann"})
        assert answer.headers["location"] == "/login?error=no_server"
        assert "Choose a server." in (await browser.get("/login?error=no_server")).text
        assert embys["North"].passwords == embys["South"].passwords == []


async def test_password_is_not_sent_to_another_server_at_the_same_address(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        embys["South"].id = "Other"
        assert (await sign_in(browser, "South", "ben", "South-ben")).startswith("/login?error=unknown_server")
        assert embys["South"].passwords == []


async def test_choice_stays_after_a_wrong_password(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        key = (await choices(browser))["Cinema South"]
        failed = await sign_in(browser, "South", "ben", "wrong")
        assert failed == f"/login?error=invalid&server={key}"
        assert f'value="{key}" selected' in (await browser.get(failed)).text


async def test_only_admins_of_the_first_server_are_admins(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        assert (await admin.get("/users")).text.count("<small>Admin</small>") == 1
        assert (await sign_in(browser, "South", "ben", "South-ben")).startswith("/login?error=disabled")
        assert (await browser.get("/")).status_code == 302
        await enable(admin, "s2-ben")
        assert await sign_in(browser, "South", "ben", "South-ben") == "/"
        assert (await browser.get("/settings")).status_code == 403
        assert (await browser.get("/users")).status_code == 403
        assert await sign_in(browser, "North", "ann", "North-ann") == "/"
        assert (await browser.get("/settings")).status_code == 200


@pytest.mark.parametrize("are_down", [False, True])
@pytest.mark.parametrize("server, username", [("", ""), ("", "me"), ("Cinema North", "me"), ("Server 2", "me")])
async def test_fallback_password(embys, start, are_down, server, username):  # noqa: F811
    for emby in embys.values():
        emby.is_down = are_down
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        key = (await choices(browser)).get(server, "")
        answer = await browser.post("/login", data={"server": key, "username": username, "password": "admin"})
        # As with one server: Emby has the say about a user while it answers
        is_accepted = are_down or not key
        assert (answer.headers["location"] == "/") == is_accepted
        assert (await browser.get("/settings")).status_code == (200 if is_accepted else 302)


async def test_equal_names_do_not_lock_each_other_out(embys, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(login_limiter, "max_attempts", 100)  # of one address
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await enable(admin, "s2-sam")
        for _ in range(5):
            await sign_in(browser, "South", "sam", "wrong")
        assert (await sign_in(browser, "South", "SAM", "South-sam")).startswith("/login?error=rate_limited")
        assert await sign_in(browser, "North", "sam", "North-sam") == "/"
        # That login does not lift the other lock
        assert (await sign_in(browser, "South", "sam", "South-sam")).startswith("/login?error=rate_limited")


async def test_guesses_of_the_fallback_password_count_on_an_unknown_server(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        embys["South"].id = "Other"
        for _ in range(5):
            assert "unknown_server" in await sign_in(browser, "South", "ben", "guess")
        assert "rate_limited" in await sign_in(browser, "South", "ben", "admin")


async def test_admin_whose_server_is_no_longer_the_first_has_to_be_enabled(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "sam", "s2-ben")
        assert await sign_in(browser, "North", "ann", "North-ann") == "/"
        await enable(admin, "sam")
    async with start("South", "North") as admin, another_browser(admin.app) as browser:
        assert "disabled" in await sign_in(browser, "North", "ann", "North-ann")
        await enable(admin, "ann")
        assert await sign_in(browser, "North", "ann", "North-ann") == "/"
        assert (await browser.get("/settings")).status_code == 403
        assert await sign_in(browser, "North", "sam", "North-sam") == "/"  # an admin enabled this one


async def test_nothing_counts_as_a_guess_that_nobody_checked(embys, start, monkeypatch):  # noqa: F811
    """Without a fallback password, neither a forgotten choice nor another server at the address does."""
    from empulse.config import settings

    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        monkeypatch.setattr(settings, "auth_password", "")
        await synced("ann", "s2-ben")
        embys["South"].id = "Other"
        for _ in range(6):
            assert await sign_in(browser, "", "ann", "North-ann") == "/login?error=no_server"
            assert "unknown_server" in await sign_in(browser, "South", "ben", "South-ben")
        assert await sign_in(browser, "North", "ann", "North-ann") == "/"


async def test_admin_who_is_none_any_more_is_logged_out(embys, start):  # noqa: F811
    async with start("North") as admin, another_browser(admin.app) as browser, another_browser(admin.app) as other:
        await synced("ann", "sam")
        await enable(admin, "sam")
        assert await sign_in(browser, "", "ann", "North-ann") == "/"
        assert await sign_in(other, "", "sam", "North-sam") == "/"
        assert (await browser.get("/users")).status_code == 200
        embys["North"].admins = ()
        admin.app.state.poller._next_metadata_sync = 0

        async def is_logged_out():
            return (await browser.get("/users")).headers.get("location") == "/login"

        await until(is_logged_out)
        assert (await admin.get("/users")).status_code == (await other.get("/")).status_code == 200
        assert await sign_in(browser, "", "ann", "North-ann") == "/"
        assert (await browser.get("/users")).status_code == 403


async def test_admin_stays_logged_in_if_emby_does_not_say_what_they_are(embys, start, monkeypatch):  # noqa: F811
    async with start("North") as admin, another_browser(admin.app) as browser:
        await synced("ann")
        assert await sign_in(browser, "", "ann", "North-ann") == "/"
        monkeypatch.setattr(embys["North"], "user", lambda user: {"Id": user, "Name": "Renamed", "ServerId": "North"})
        await admin.app.state.poller._sync_metadata()
        assert "Renamed" in (await admin.get("/users")).text
        assert (await browser.get("/users")).status_code == 200


@pytest.mark.parametrize("password, sent, location", [
    ("pässwort", "pässwort", "/"), ("pässwort", "passwort", "/login?error=invalid"), ("admin", "ädmin", "/login?error=invalid"),
])
async def test_fallback_password_can_have_umlauts(embys, start, monkeypatch, password, sent, location):  # noqa: F811
    from empulse.config import settings

    async with start("North") as admin, another_browser(admin.app) as browser:
        monkeypatch.setattr(settings, "auth_password", password)
        assert await sign_in(browser, "", "", sent) == location


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError])
async def test_fallback_password_works_however_emby_fails(embys, start, monkeypatch, error):  # noqa: F811
    from empulse.config import settings

    def fail(request):
        raise error("down")

    async with start("North") as admin, another_browser(admin.app) as browser:
        embys["North"].answer = fail
        assert await sign_in(browser, "", "ann", "admin") == "/"
        monkeypatch.setattr(settings, "auth_password", "")
        assert await sign_in(browser, "", "ann", "North-ann") == "/login?error=emby_down"


@pytest.mark.parametrize("body", ["<html>Bad gateway</html>", "{}", "[]", '{"User": {}}', '{"User": null}'])
@pytest.mark.parametrize("servers", [("North",), ("North", "South")])
async def test_fallback_password_works_if_a_proxy_answers_for_emby(embys, start, servers, body):  # noqa: F811
    from empulse.config import settings

    async with start(*servers) as admin, another_browser(admin.app) as browser:
        await synced("ann")
        answer = embys["North"].answer
        embys["North"].answer = lambda request: (
            httpx.Response(200, text=body) if request.url.path == "/Users/AuthenticateByName" else answer(request))
        server = "North" if len(servers) > 1 else ""
        assert await sign_in(browser, server, "ann", settings.auth_password) == "/"
        assert "error=invalid" in await sign_in(browser, server, "ann", "wrong")
