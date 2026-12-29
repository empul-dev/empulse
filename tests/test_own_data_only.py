"""Someone who is no admin gets nothing about what others watch, on any route.

The routes come from the app itself. A new one is asked too, and a parameter unknown here fails.
"""

import re
from datetime import datetime, timedelta, timezone
from itertools import product
from urllib.parse import quote, urlencode

import httpx
import pytest
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from empulse.activity.session_state import SessionStateTracker
from empulse.db import history as history_db, libraries as libraries_db, users as users_db
from empulse.emby.models import EmbyStoredItem, EmbyUsedItem, EmbyUser
from empulse.i18n import DEFAULT_LANGUAGE, LANGUAGES
from empulse.web.auth import COOKIE_NAME
from empulse.web.rate_limit import api_limiter
from tests.test_web import _create_viewer_session, client  # noqa: F401

NOW = datetime.now(timezone.utc)
# What only Bob's plays contain
BOB = {
    "user_id": "bob-id", "user_name": "Bob Secret", "client": "SecretPlayer", "device_name": "SecretTV",
    "ip_address": "203.0.113.77",
}
BOBS_TITLES = [
    {"item_id": "secret-movie", "item_name": "Secret Heist", "item_type": "Movie", "year": 1987},
    {"item_id": "secret-episode", "item_name": "Secret Pilot", "item_type": "Episode",
     "series_name": "Secret Show", "series_id": "secret-series"},
]
SECRETS = {*BOB.values()} | {
    str(value) for title in BOBS_TITLES for key, value in title.items() if key not in ("item_type", "year")
}
ALICE = {
    "user_id": "alice-id", "user_name": "Alice", "client": "Emby Web", "device_name": "Laptop",
    "ip_address": "192.168.1.5",
}
# Both watch these, so Bob's plays would change Alice's numbers and posters
SHARED_TITLES = [
    {"item_id": "movie", "item_name": "Heat", "item_type": "Movie", "year": 1995},
    {"item_id": "episode", "item_name": "Pilot", "item_type": "Episode", "series_name": "Andor", "series_id": ""},
]
# Emby gave the ID of the movie Alice watched to another one, which Bob watched
REUSED_ID = [
    {"item_id": "reused", "item_name": title, "item_type": "Movie", "year": 2000} for title in ("Old", "Secret New")
]
# Only Bob's plays have the ID under which this series was renamed
RENAMED = {"item_id": "renamed", "item_name": "Pilot", "item_type": "Episode", "series_name": "Lost", "series_id": ""}
# In Emby, watched by Bob only
UNSEEN = [
    {"item_id": "unseen", "item_name": "Dune", "item_type": "Movie", "year": 2021},
    {"item_id": "unseen-episode", "item_name": "Good News", "item_type": "Episode",
     "series_name": "Severance", "series_id": "unseen-series"},
]

PATH_VALUES = {
    "position": ["0"],
    "user_id": ["bob-id", "alice-id"],
    "item_id": ["secret-movie", "secret-series", "secret-episode", "movie", "episode", "unseen", "reused", "renamed"],
    "history_id": ["1", "101", "102"],
    "item_type": ["Movie", "Episode"],
    "session_key": ["bob-session"],
    "play_id": ["1", "101"],
    "repair_id": ["1"],
}
# The first value is what the request has without the parameter. Each other one is asked for once.
QUERY_VALUES = {
    "user_id": [None, "bob-id"],
    "name": [None, "Secret Show", "Andor", "Lost"],
    "type": [None, "series"],
    "days": ["30", "365"],
    "year": [str(NOW.year)],
    "metric": [None, "duration"],
    "search": [None, "Secret", "a"],
    "format": [None, "json"],
    "sort_by": [None, "user"],
    "sort_order": [None, "asc"],
    "sort": [None, "year_desc"],
    "kind": [None, "Movie"],
    "item_type": [None, "Movie"],
    "play_method": [None, "Transcode"],
    "stream_kind": [None, "Remux"],
    "library_id": [None, "lib"],
    "unused_for": [None, "60"],
    "plays": [None, "never"],
    "page": [None, "2"],
    "page_size": [None, "1"],
    "limit": [None, "1"],
    "w": [None, "300"],
    "placeholder": [None, "0"],
    "error": [None, "invalid"],
    "recent": [None, "1"],
    "server": [None, "key"],
}
# Not from a router of Empulse: static files, the API description, and the WebSocket, which only says "refresh"
OTHER_ROUTES = {"/static", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc", "/ws"} | {
    f"/static/texts-{name}.js" for name in LANGUAGES.keys() - {DEFAULT_LANGUAGE}}


def api_routes(app) -> list[RouteContext]:
    routes = list(iter_route_contexts(app.routes))
    others = {route.path for route in routes if not isinstance(route.original_route, APIRoute)}
    assert others <= OTHER_ROUTES, "Check what a normal user gets there, then add it"
    return [route for route in routes if isinstance(route.original_route, APIRoute)]


def query_names(dependant) -> set[str]:
    names = {field.alias for field in dependant.query_params}
    return names.union(*(query_names(sub) for sub in dependant.dependencies))


def paths(route: RouteContext) -> list[str]:
    names = re.findall(r"{(\w+)", route.path)
    return [
        re.sub(r"{(\w+)[^}]*}", lambda m: quote(values[m[1]]), route.path)
        for combination in product(*(PATH_VALUES[name] for name in names))
        for values in [dict(zip(names, combination))]
    ]


def urls(app) -> list[str]:
    """Everything that can be read, each parameter once with each value."""
    found = []
    for route in api_routes(app):
        if "GET" not in route.methods:
            continue
        names = sorted(query_names(route.dependant))
        usual = {name: QUERY_VALUES[name][0] for name in names}
        queries = [usual] + [usual | {name: value} for name in names for value in QUERY_VALUES[name][1:]]
        if {"type", "name"} <= usual.keys():
            queries += [usual | {"type": "series", "name": name} for name in QUERY_VALUES["name"][1:]]
        for path, query in product(paths(route), queries):
            text = urlencode({name: value for name, value in query.items() if value is not None})
            found.append(f"{path}?{text}" if text else path)
    return found


class Emby:
    """Knows its catalog, but cannot be asked for a single item, so that pages fall back to the plays."""

    CATALOG = [
        {"Id": "unseen", "Name": "Dune", "Type": "Movie", "ProductionYear": 2021},
        {"Id": "unseen-series", "Name": "Severance", "Type": "Series", "ProductionYear": 2022},
        {"Id": "movie", "Name": "Heat", "Type": "Movie", "ProductionYear": 1995},
    ]

    base_url = server_name = "emby"

    async def get_users(self):
        return [EmbyUser(Id="alice-id")]

    async def get_used_items(self, user_id):
        return []

    async def get_items_marked_as_played(self, user_id):
        secret = EmbyUsedItem(Id="secret-movie", Name="Secret Heist", Type="Movie")
        return [secret] if user_id == "bob-id" else []

    async def get_stored_items(self, item_type):
        return [
            EmbyStoredItem.model_validate(item | {"DateCreated": "2001-01-01T00:00:00Z"})
            for item in self.CATALOG if item["Type"] == item_type
        ]

    def web_link(self, item_id):
        return item_id

    async def get_item(self, item_id):
        raise httpx.ConnectError("down")

    async def get_catalog_page(self, **kwargs):
        return {"items": self.CATALOG, "total": len(self.CATALOG)}

    async def get_recently_added(self, **kwargs):
        return self.CATALOG

    async def get_movie_ratings(self, ids):
        return {}

    async def get_item_image(self, item_id, kind, width, **kwargs):
        return None

    async def get_user_image(self, user_id, width):
        return None


async def add_plays(db, first_id: int, user: dict, titles: list[dict], hours_ago: int) -> None:
    for i, title in enumerate(titles):
        start = NOW - timedelta(hours=hours_ago + i)
        play_id = await history_db.insert_history_returning_id(db, {
            **user, **title, "session_key": f"{user['user_id']}{i}", "play_method": "Transcode",
            "started_at": start.isoformat(), "stopped_at": (start + timedelta(minutes=50)).isoformat(),
            "duration_seconds": 3000, "percent_complete": 90, "watched": 1,
            "stream_info": '{"video": {"height": 1080}, "media": {"bitrate": 5000000},'
                           ' "transcode": {"reasons": ["ContainerNotSupported"]}}',
        })
        await db.execute("UPDATE history SET id = ? WHERE id = ?", [first_id + i, play_id])
    await db.commit()


def start_stream(app, user: dict, title: dict) -> None:
    key = user["user_id"].replace("-id", "-session")
    app.state.state_tracker.update_session(key, {"session_key": key, **user, **title})


async def add_bob(client) -> None:  # noqa: F811
    db = client._test_db
    await users_db.upsert_user(db, {"is_first_server": True,
        "emby_user_id": "bob-id", "username": "Bob Secret", "is_admin": 0, "thumb_url": None, "last_seen": None,
    })
    # Later than Alice's, so that they would also decide the poster of a shared series
    shared = [{**title, "series_id": "secret-series"} if "series_id" in title else title for title in SHARED_TITLES]
    await add_plays(db, 101, BOB, [*BOBS_TITLES, *shared, *UNSEEN, REUSED_ID[1], {**RENAMED, "series_id": "renamed-series"}], hours_ago=1)
    # In the period before the last 30 days, and more than one page of the history
    await add_plays(db, 201, BOB, SHARED_TITLES[:1] * 60, hours_ago=40 * 24)
    start_stream(client._test_app, BOB, BOBS_TITLES[0])


@pytest.fixture
async def alice(client, monkeypatch):  # noqa: F811
    """Her session token. She has some plays and a stream, and Bob is not there yet."""
    app, db = client._test_app, client._test_db
    monkeypatch.setattr(api_limiter, "limit", 100_000)
    app.state.emby_client = Emby()
    app.state.state_tracker = SessionStateTracker()
    await libraries_db.upsert_library(
        db, {"emby_library_id": "lib", "name": "Movies", "library_type": "movies", "item_count": 2})
    token = await _create_viewer_session(db, "alice-id", "Alice")
    await db.executemany(
        "INSERT INTO movie_identity VALUES ('reused', ?, 2000, ?, 'reused', 'none', '', 0)",
        [("Old", "title:old"), ("Secret New", "title:new")])
    await db.execute("INSERT INTO series_identity VALUES ('renamed-series', 'Lost', 'Lost (2004)')")
    await add_plays(db, 1, ALICE, [*SHARED_TITLES, REUSED_ID[0], RENAMED], hours_ago=20)
    start_stream(app, ALICE, SHARED_TITLES[0])
    return token


async def ask_all(client, token: str) -> dict[str, tuple[int, str]]:  # noqa: F811
    client.cookies.set(COOKIE_NAME, token)
    answers = {}
    for url in urls(client._test_app):
        answer = await client.get(url)
        answers[url] = answer.status_code, re.sub(r'nonce="[^"]*"', "", answer.text)
    return answers


async def test_no_route_tells_a_normal_user_about_others(client, alice):  # noqa: F811
    """What Alice gets is the same with and without Bob, also while answers for an admin are remembered."""
    admin = client.cookies[COOKIE_NAME]
    alone = await ask_all(client, alice)
    assert "Heat" in alone["/api/now-playing"][1] and "Heat" in alone["/api/stats-cards?days=30"][1]
    await add_bob(client)

    everyone = await ask_all(client, admin)
    for_alice = await ask_all(client, alice)
    assert await ask_all(client, admin) == everyone

    for url, (status, text) in for_alice.items():
        # What she typed into the address herself may come back
        found = [secret for secret in SECRETS if secret in text and quote(secret) not in url
                 and urlencode({"": secret})[1:] not in url]
        assert not found, f"{url} names {found}"
        assert (status, text) == alone[url], f"{url} depends on the plays of others"
    seen = " ".join(text for _, text in everyone.values())
    assert all(secret in seen for secret in SECRETS), "This test would not notice them"


async def test_answers_for_a_normal_user_are_not_given_to_an_admin(client, alice):  # noqa: F811
    """The other order: Alice asks first after a change."""
    admin = client.cookies[COOKIE_NAME]
    await add_bob(client)
    charts = [url for url in urls(client._test_app) if url.startswith(("/api/charts/", "/api/stats-cards"))]

    async def ask(token):
        client.cookies.set(COOKIE_NAME, token)
        return {url: (await client.get(url)).text for url in charts}

    await ask(alice)
    after_alice = await ask(admin)
    await client._test_db.execute("UPDATE history SET watched = watched")  # forgets every answer
    assert await ask(admin) == after_alice


async def test_a_normal_user_can_change_nothing(client, alice):  # noqa: F811
    client.cookies.set(COOKIE_NAME, alice)
    for route in api_routes(client._test_app):
        for method, path in product(route.methods - {"GET", "HEAD"}, paths(route)):
            if path not in ("/login", "/logout", "/api/display-choice"):
                assert (await client.request(method, path)).status_code == 403, f"{method} {path}"


async def test_what_is_only_for_admins(client, alice):  # noqa: F811
    await add_bob(client)
    refused = ["/cleanup", "/api/cleanup-table", "/users", "/users/bob-id", "/api/charts/top-users", "/api/charts/top-users-stream-type",
               "/transcoding", "/api/transcode-causes", "/api/img/user/bob-id"]
    texts = {
        "/": ['href="/users"', 'href="/cleanup"', 'href="/transcoding"'],
        "/history": ['<select name="user_id"'],
        "/graphs": ["g-top-users", "g-user-stream", "Unique Users"],
        "/api/stats-cards": ["Most Active Users", "Most Popular Movies", "Most Popular TV Shows"],
        "/item/movie": ["<h2>User Stats"],
        "/libraries/Movie": ["Most Active Users", " users"],
    }
    for url in refused:
        assert (await client.get(url)).status_code == 200, url
    for url, expected in texts.items():
        page = (await client.get(url)).text
        assert all(text in page for text in expected), url

    client.cookies.set(COOKIE_NAME, alice)
    for url in refused:
        assert (await client.get(url)).status_code == 403, url
    for url, hidden in texts.items():
        answer = await client.get(url)
        assert answer.status_code == 200
        assert not [text for text in hidden if text in answer.text], url
    assert 'href="/users/alice-id"' in (await client.get("/")).text
    assert (await client.get("/api/img/user/alice-id")).headers["cache-control"].startswith("private")


async def test_unwatched_means_not_watched_by_oneself(client, alice):  # noqa: F811
    await add_bob(client)

    async def titles():
        return [item["name"] for item in (await client.get("/api/unwatched")).json()["items"]]

    assert await titles() == []
    client.cookies.set(COOKIE_NAME, alice)
    assert await titles() == ["Dune", "Severance"]


async def test_a_user_without_an_id_is_not_everyone(client, alice):  # noqa: F811
    client.cookies.set(COOKIE_NAME, await _create_viewer_session(client._test_db, "", "Nobody"))
    assert (await client.get("/api/export/history?format=json")).json() == []
