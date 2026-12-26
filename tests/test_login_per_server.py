"""Signing in with a name and password of one of several servers, on a running Empulse."""

import asyncio
import json
import re
from contextlib import asynccontextmanager

import httpx
import pytest

from empulse.database import get_db
from empulse.sign_in import SignIn, WaitingSignIns
from empulse.web.auth import LoginRateLimiter, login_limiter
from tests.test_same_title import Library, movie, series
from tests.test_server_outages import cinemas, start, synced, until  # noqa: F401


class Emby(Library):
    """A fake Emby that also checks passwords, which are "<server>-<user>"."""

    def __init__(self, name, *users, admins=(), items=()):
        super().__init__(name, *users, items=items)
        self.admins = admins
        self.password = None  # of everyone, instead of "<server>-<user>"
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
        if user not in self.users or sent["Pw"] != (self.password or f"{self.name}-{user}"):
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


async def sign_in(browser, username, password) -> str:
    answer = await browser.post("/login", data={"username": username, "password": password})
    return answer.headers.get("location", "")


async def enable(admin, user_id):
    assert (await admin.put(f"/api/users/{user_id}/enabled", json={"enabled": True})).status_code == 200


async def test_login_page_says_nothing_about_the_servers(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        page = (await browser.get("/login")).text
        embys["South"].is_down = True
        failed = await browser.post("/login", data={"username": "ann", "password": "wrong"}, follow_redirects=True)
        for text in (page, failed.text):
            assert "<select" not in text and "Cinema" not in text and "Server" not in text


async def test_password_is_sent_only_to_servers_with_that_user(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        await enable(admin, "s2-ben")
        assert await sign_in(browser, "Ben", "South-ben") == "/"
        assert 'href="/users/s2-ben"' in (await browser.get("/")).text
        assert (embys["North"].passwords, embys["South"].passwords) == ([], ["South-ben"])
        assert await sign_in(browser, "nobody", "secret") == "/login?error=invalid"
        assert (embys["North"].passwords, embys["South"].passwords) == ([], ["South-ben"])


async def test_password_decides_between_equal_names(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await enable(admin, "s2-sam")
        for password, user_id in (("North-sam", "sam"), ("South-sam", "s2-sam")):
            assert await sign_in(browser, "sam", password) == "/"
            assert f'href="/users/{user_id}"' in (await browser.get("/")).text


async def test_user_who_is_new_in_emby_can_sign_in_before_the_next_sync(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "sam", "s2-ben")
        embys["South"].users += ["ann", "new"]
        assert await sign_in(browser, "new", "South-new") == "/login?error=disabled"
        assert await sign_in(browser, "ann", "South-ann") == "/login?error=disabled"  # only North is known to have one
        await enable(admin, "s2-new")
        assert await sign_in(browser, "new", "South-new") == "/"


def offered(page: str) -> dict[str, str]:
    return {name: key for key, name in re.findall(r'<option value="([^"]+)"[^>]*>([^<]+)</option>', page)}


async def ask_sam(browser) -> tuple[dict, dict]:
    """The servers offered after the right password, and what the page sends back."""
    answer = await browser.post("/login", data={"username": "sam", "password": "both"})
    assert answer.status_code == 200, answer.headers
    assert "empulse_session" not in answer.headers.get("set-cookie", "")
    return offered(answer.text), dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]+)"', answer.text))


@pytest.fixture
def equal_passwords(embys):
    for emby in embys.values():
        emby.password = "both"


async def test_asks_for_the_server_only_if_the_password_fits_several(embys, equal_passwords, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        assert await sign_in(browser, "sam", "both") == "/"  # may only use one of them
        await enable(admin, "s2-sam")
        await browser.post("/logout")
        servers, hidden = await ask_sam(browser)
        assert list(servers) == ["Cinema North", "Cinema South"]
        assert (await browser.get("/")).status_code == 302
        answer = await browser.post("/login", data={**hidden, "server": servers["Cinema South"]})
        assert answer.headers["location"] == "/"
        assert 'href="/users/s2-sam"' in (await browser.get("/")).text
        again = await browser.post("/login", data={**hidden, "server": servers["Cinema North"]})
        assert again.headers["location"] == "/login?error=expired"


async def test_choice_is_limited_to_what_the_password_opened(embys, equal_passwords, start, monkeypatch):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await enable(admin, "s2-sam")
        for changed in ({"server": "7"}, {"server": ""}, {"server": "x"}, {"choice": "guessed"}):
            servers, hidden = await ask_sam(browser)
            answer = await browser.post("/login", data={**hidden, "server": servers["Cinema South"], **changed})
            assert answer.headers["location"] == "/login?error=expired"
        servers, hidden = await ask_sam(browser)
        await admin.put("/api/users/s2-sam/enabled", json={"enabled": False})
        answer = await browser.post("/login", data={**hidden, "server": servers["Cinema South"]})
        assert answer.headers["location"] == "/login?error=disabled"
        await enable(admin, "s2-sam")
        monkeypatch.setattr("empulse.sign_in.CHOICE_SECONDS", -1)
        servers, hidden = await ask_sam(browser)
        answer = await browser.post("/login", data={**hidden, "server": servers["Cinema South"]})
        assert answer.headers["location"] == "/login?error=expired"


async def test_linked_users_are_not_asked_for_the_server(embys, equal_passwords, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")
        await enable(admin, "s2-sam")
        await admin.post("/api/linked-users", data={"user_ids": ["sam", "s2-sam"]})
        assert await sign_in(browser, "sam", "both") == "/"


async def test_login_does_not_wait_for_a_server_that_hangs(embys, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr("empulse.sign_in.GRACE_SECONDS", 0.05)
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam")
        await enable(admin, "sam")

        async def hang(*args):
            await asyncio.sleep(60)

        monkeypatch.setattr(admin.app.state.connections.clients[1], "authenticate_user", hang)
        async with asyncio.timeout(2):
            assert await sign_in(browser, "sam", "North-sam") == "/"


@pytest.mark.parametrize("username", ["ann", "ben", "nobody"])
async def test_an_outage_does_not_tell_who_exists(embys, start, username):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        embys["South"].is_down = True
        failed = await sign_in(browser, username, "wrong")
        assert failed == "/login?error=partly_down"
        assert "Check your username and password" in (await browser.get(failed)).text
        for _ in range(4):
            await sign_in(browser, username, "wrong")
        assert await sign_in(browser, username, "wrong") == "/login?error=rate_limited"


async def test_password_is_not_sent_to_another_server_at_the_same_address(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        embys["South"].id = "Other"
        assert await sign_in(browser, "ben", "South-ben") == "/login?error=partly_down"
        assert embys["North"].passwords == embys["South"].passwords == []


@pytest.mark.parametrize("down", [(), ("South",), ("North", "South")])
@pytest.mark.parametrize("username", ["", "me", "ann"])
async def test_fallback_password(embys, start, down, username):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        for name in down:
            embys[name].is_down = True
        # As with one server: Emby has the say about a user while it answers
        is_accepted = bool(down) or not username
        assert (await sign_in(browser, username, "admin") == "/") == is_accepted
        assert (await browser.get("/settings")).status_code == (200 if is_accepted else 302)


@pytest.fixture
def two_sams(embys, start, monkeypatch):  # noqa: F811
    @asynccontextmanager
    async def two_sams():
        monkeypatch.setattr(login_limiter, "max_attempts", 100)  # of one address
        async with start("North", "South") as admin, another_browser(admin.app) as browser:
            await synced("sam", "s2-sam")
            await enable(admin, "sam")
            await enable(admin, "s2-sam")
            yield browser
    return two_sams


async def test_own_login_does_not_help_to_guess_the_password_of_an_equal_name(embys, two_sams):
    async with two_sams() as browser:
        for _ in range(4):
            await sign_in(browser, "sam", "wrong")
        assert await sign_in(browser, "SAM", "North-sam") == "/"  # South refuses this one too
        asked = len(embys["South"].passwords)
        # The message does not tell that the name is on another server
        assert await sign_in(browser, "sam", "South-sam") == "/login?error=invalid"
        assert len(embys["South"].passwords) == asked
        assert await sign_in(browser, "sam", "North-sam") == "/"


async def test_changing_the_own_password_does_not_help_either(embys, two_sams):
    async with two_sams() as browser:
        for number in range(5):
            embys["North"].password = f"guess{number}"
            assert await sign_in(browser, "sam", f"guess{number}") == "/"
        assert await sign_in(browser, "sam", "South-sam") == "/login?error=invalid"


async def test_signing_in_often_does_not_lock_an_equal_name(embys, two_sams):
    async with two_sams() as browser:
        for _ in range(10):
            assert await sign_in(browser, "sam", "North-sam") == "/"
        assert await sign_in(browser, "sam", "South-sam") == "/"


@pytest.mark.parametrize("username", ["ann", "nobody"])
async def test_a_wrong_api_key_does_not_tell_who_exists(embys, start, username):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        answer = embys["North"].answer
        embys["North"].answer = lambda request: httpx.Response(401) if request.url.path == "/Users" else answer(request)
        assert await sign_in(browser, username, "wrong") == "/login?error=partly_down"
        assert await sign_in(browser, "ann", "North-ann") == "/"


async def test_password_is_not_sent_where_the_user_was_missing(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "sam", "s2-sam")
        await get_db().execute("UPDATE users SET is_missing = 1 WHERE emby_user_id = 's2-sam'")
        await get_db().commit()
        embys["South"].users.remove("sam")
        await sign_in(browser, "sam", "wrong")
        assert (embys["North"].passwords, embys["South"].passwords) == (["wrong"], [])


async def test_every_server_that_accepted_forgets_the_typos(embys, equal_passwords, two_sams):
    async with two_sams() as browser:
        for _ in range(4):
            await sign_in(browser, "sam", "wrong")
        servers, hidden = await ask_sam(browser)
        await browser.post("/login", data={**hidden, "server": servers["Cinema North"]})
        await sign_in(browser, "sam", "wrong")
        assert list((await ask_sam(browser))[0]) == ["Cinema North", "Cinema South"]


@pytest.mark.parametrize("username", ["sam", "ben", "nobody"])
async def test_a_hanging_server_is_waited_for_once(embys, start, monkeypatch, username):  # noqa: F811
    """Or the time would tell who exists there."""
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("sam", "s2-sam", "s2-ben")
        waited = []

        async def hang(*args):
            waited.append(username)
            raise httpx.ReadTimeout("hangs")

        south = admin.app.state.connections.clients[1]
        monkeypatch.setattr(south, "authenticate_user", hang)
        monkeypatch.setattr(south, "get_users", hang)
        assert await sign_in(browser, username, "wrong") == "/login?error=partly_down"
        assert len(waited) == 1


async def test_a_forbidden_login_looks_like_a_wrong_password(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        answer = embys["North"].answer
        embys["North"].answer = lambda request: (
            httpx.Response(403) if request.url.path == "/Users/AuthenticateByName" else answer(request))
        assert await sign_in(browser, "ann", "North-ann") == "/login?error=invalid"


async def test_an_outage_does_not_lock_who_could_not_be_checked(embys, two_sams, monkeypatch):
    from empulse.config import settings

    async with two_sams() as browser:
        await synced("s2-ben")
        await get_db().execute("UPDATE users SET enabled = 1")
        await get_db().commit()
        monkeypatch.setattr(settings, "auth_password", "")
        embys["South"].is_down = True
        for _ in range(6):
            assert await sign_in(browser, "ben", "South-ben") in ("/login?error=partly_down", "/login?error=emby_down")
        embys["South"].is_down = False
        assert await sign_in(browser, "ben", "South-ben") == "/"


async def test_fallback_password_forgets_the_typos_of_the_name(embys, start):  # noqa: F811
    async with start("North") as admin, another_browser(admin.app) as browser:
        embys["North"].is_down = True
        for _ in range(4):
            await sign_in(browser, "me", "wrong")
        assert await sign_in(browser, "me", "admin") == "/"
        await sign_in(browser, "me", "wrong")
        assert await sign_in(browser, "me", "admin") == "/"


@pytest.mark.parametrize("has_fallback", [True, False])
async def test_outage_mentions_the_local_password_only_if_there_is_one(embys, start, monkeypatch, has_fallback):  # noqa: F811
    from empulse.config import settings

    async with start("North") as admin, another_browser(admin.app) as browser:
        monkeypatch.setattr(settings, "auth_password", "admin" if has_fallback else "")
        page = (await browser.get("/login?error=emby_down")).text
        assert "Emby is unavailable" in page
        assert page.count("local admin password") == has_fallback


def test_spellings_of_a_name_share_one_lock():
    limiter = LoginRateLimiter(max_attempts=100)
    for name in ("Strauß", "STRAUSS", "strauss ", "strauß", "Strauss"):
        limiter.record("10.0.0.1", name)
    assert limiter.is_limited("10.0.0.2", "strauß")


def test_waiting_sign_ins_are_limited(monkeypatch):
    monkeypatch.setattr("empulse.sign_in.MAX_WAITING", 1)
    waiting = WaitingSignIns()
    sam = SignIn(0, "sam", "Sam", is_admin=False, server_id="North")
    first, second = waiting.add([sam]), waiting.add([sam])
    assert (waiting.take(first, 0), waiting.take(second, 0)) == (None, sam)


async def test_nothing_counts_as_a_guess_that_nobody_checked(embys, start, monkeypatch):  # noqa: F811
    from empulse.config import settings

    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        monkeypatch.setattr(settings, "auth_password", "")
        await synced("ann", "s2-ben")
        for emby in embys.values():
            emby.is_down = True
        for _ in range(6):
            assert await sign_in(browser, "ann", "North-ann") == "/login?error=partly_down"
        for emby in embys.values():
            emby.is_down = False
        assert await sign_in(browser, "ann", "North-ann") == "/"


async def test_guesses_of_the_fallback_password_count_while_emby_is_down(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        for emby in embys.values():
            emby.is_down = True
        for _ in range(5):
            assert await sign_in(browser, "ben", "guess") == "/login?error=partly_down"
        assert await sign_in(browser, "ben", "admin") == "/login?error=rate_limited"


async def test_only_admins_of_the_first_server_are_admins(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "s2-ben")
        assert (await admin.get("/users")).text.count("<small>Admin</small>") == 1
        assert await sign_in(browser, "ben", "South-ben") == "/login?error=disabled"
        assert (await browser.get("/")).status_code == 302
        await enable(admin, "s2-ben")
        assert await sign_in(browser, "ben", "South-ben") == "/"
        assert (await browser.get("/settings")).status_code == 403
        assert (await browser.get("/users")).status_code == 403
        assert await sign_in(browser, "ann", "North-ann") == "/"
        assert (await browser.get("/settings")).status_code == 200


async def test_admin_whose_server_is_no_longer_the_first_has_to_be_enabled(embys, start):  # noqa: F811
    async with start("North", "South") as admin, another_browser(admin.app) as browser:
        await synced("ann", "sam", "s2-ben")
        assert await sign_in(browser, "ann", "North-ann") == "/"
        await enable(admin, "sam")
    async with start("South", "North") as admin, another_browser(admin.app) as browser:
        assert "disabled" in await sign_in(browser, "ann", "North-ann")
        await enable(admin, "ann")
        assert await sign_in(browser, "ann", "North-ann") == "/"
        assert (await browser.get("/settings")).status_code == 403
        assert await sign_in(browser, "sam", "North-sam") == "/"  # an admin enabled this one


async def test_admin_who_is_none_any_more_is_logged_out(embys, start):  # noqa: F811
    async with start("North") as admin, another_browser(admin.app) as browser, another_browser(admin.app) as other:
        await synced("ann", "sam")
        await enable(admin, "sam")
        assert await sign_in(browser, "ann", "North-ann") == "/"
        assert await sign_in(other, "sam", "North-sam") == "/"
        assert (await browser.get("/users")).status_code == 200
        poller = admin.app.state.poller

        async def is_sync_over():
            return poller._is_metadata_synced

        await until(is_sync_over)  # its end sets the time of the next one
        embys["North"].admins = ()
        poller._next_metadata_sync = 0

        async def is_logged_out():
            return (await browser.get("/users")).headers.get("location") == "/login"

        await until(is_logged_out)
        assert (await admin.get("/users")).status_code == (await other.get("/")).status_code == 200
        assert await sign_in(browser, "ann", "North-ann") == "/"
        assert (await browser.get("/users")).status_code == 403


async def test_admin_stays_logged_in_if_emby_does_not_say_what_they_are(embys, start, monkeypatch):  # noqa: F811
    async with start("North") as admin, another_browser(admin.app) as browser:
        await synced("ann")
        assert await sign_in(browser, "ann", "North-ann") == "/"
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
        assert await sign_in(browser, "", sent) == location


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError])
async def test_fallback_password_works_however_emby_fails(embys, start, monkeypatch, error):  # noqa: F811
    from empulse.config import settings

    def fail(request):
        raise error("down")

    async with start("North") as admin, another_browser(admin.app) as browser:
        embys["North"].answer = fail
        assert await sign_in(browser, "ann", "admin") == "/"
        monkeypatch.setattr(settings, "auth_password", "")
        assert await sign_in(browser, "ann", "North-ann") == "/login?error=emby_down"


@pytest.mark.parametrize("body", ["<html>Bad gateway</html>", "{}", "[]", '{"User": {}}', '{"User": null}'])
@pytest.mark.parametrize("servers", [("North",), ("North", "South")])
async def test_fallback_password_works_if_a_proxy_answers_for_emby(embys, start, servers, body):  # noqa: F811
    from empulse.config import settings

    async with start(*servers) as admin, another_browser(admin.app) as browser:
        await synced("ann")
        answer = embys["North"].answer
        embys["North"].answer = lambda request: (
            httpx.Response(200, text=body) if request.url.path == "/Users/AuthenticateByName" else answer(request))
        assert await sign_in(browser, "ann", settings.auth_password) == "/"
        assert await sign_in(browser, "ann", "wrong") == f"/login?error={'partly_down' if len(servers) > 1 else 'emby_down'}"
