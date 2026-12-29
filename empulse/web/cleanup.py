"""Cleanup: which movies and series nobody has used for a long time, and the space they take. For admins."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Literal, NamedTuple

from fastapi import APIRouter, Depends, Request

from empulse import database
from empulse.app import templates
from empulse.cleanup import Play, Size, Storage, Title, combine, months_ago
from empulse.db import cleanup as cleanup_db, libraries as libraries_db
from empulse.emby import cache as emby_cache
from empulse.emby.client import EmbyClient, describe_problem
from empulse.emby.storage import load_storage
from empulse.i18n import mark, t
from empulse.play_scope import PlayScope
from empulse.titles import canonical_name
from empulse.web.deps import admin_only, get_scope
from empulse.web.display import display_tz
from empulse.web.servers import by_server, client_for, connections_of, servers_to_ask

logger = logging.getLogger("empulse.cleanup")

router = APIRouter(dependencies=[Depends(admin_only)])

WAIT_SECONDS = 10  # then the page asks again, because a proxy may not wait as long as Emby takes
UNUSED_FOR = {6: mark("6 months"), 12: mark("1 year"), 24: mark("2 years"), 36: mark("3 years"), 60: mark("5 years")}
PLAYS = {
    "": mark("Played or not"), "never": mark("Never played"), "played": mark("Played before"),
    "unknown": mark("Played, date unknown"),
}
NOTHING_FOUND = {
    "": mark("Every title was played or added in the last %(time)s."),
    "never": mark("There is no title that was added more than %(time)s ago and never played."),
    "played": mark("There is no title that was last played more than %(time)s ago."),
    "unknown": mark("For every played title, Emby knows when that was."),
}
PAGE_SIZES = (25, 50, 100)
NO_LIBRARIES_OF = ("music", "audiobooks", "books", "photos", "livetv", "playlists", "boxsets")


async def _get_storage(client: EmbyClient) -> Storage:
    return await emby_cache.remember_for(
        client, ("storage",), emby_cache.CATALOG_SECONDS, lambda: load_storage(client))


def _playing_now(request: Request, scope: PlayScope) -> list[Play]:
    """Also what has just ended and is not in the history yet."""
    tracker = getattr(request.app.state, "state_tracker", None)
    now = datetime.now(timezone.utc)
    plays = []
    for s in tracker.get_unsaved_sessions() if tracker else ():
        if not scope.includes(s.get("user_id"), s.get("server_id")):
            continue
        if s.get("item_type") == "Movie":
            plays.append(Play("Movie", s.get("item_id"), canonical_name(s.get("item_name")), s.get("year"), now))
        elif s.get("item_type") == "Episode":
            plays.append(Play("Series", s.get("series_id"), canonical_name(s.get("series_name")), None, now))
    return plays


class Loaded(NamedTuple):
    titles: list[Title]
    clients: dict[int | None, EmbyClient]  # by number of the server
    problems: dict[str, str]  # by name of the server, why none of its titles are here


async def _load_titles(
    request: Request, scope: PlayScope, library_id: str
) -> Loaded | None:
    """None if Emby takes longer."""
    db = database.get_db()
    clients, problems = await servers_to_ask(request, scope)
    owner = client_for(request, library_id) if library_id else None
    if owner and owner not in clients.values():  # it was selected before another server was chosen
        owner, library_id = None, ""
    loading = {number: asyncio.ensure_future(_get_storage(client)) for number, client in clients.items()}
    if owner:
        listing = asyncio.ensure_future(emby_cache.get_catalog(owner, "", library_id, "Movie,Series"))
    tasks = [*loading.values(), *([listing] if owner else [])]
    if tasks and (await asyncio.wait(tasks, timeout=WAIT_SECONDS))[1]:
        for task in tasks:  # only stops waiting: what Emby is asked for goes on
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        return None

    connections = connections_of(request)
    names = connections.names if connections else {}
    storage = {}
    for number, task in loading.items():
        client = clients[number]
        error = task.exception() or (listing.exception() if client is owner else None)
        if error:
            logger.warning("Cleanup leaves out %s: %r", client.base_url, error)
            problems[names.get(number) or client.server_name or client.base_url] = describe_problem(error)
        else:
            storage[number] = task.result()

    plays = await cleanup_db.get_last_plays(db, scope) + _playing_now(request, scope)
    titles = combine(storage, await cleanup_db.get_movie_keys(db), plays)
    if library_id:
        in_library = {str(item["Id"]) for item in listing.result()} if owner and not listing.exception() else set()
        titles = [title for title in titles if any(stored.item_id in in_library for _, stored in title.stored)]
    return Loaded(titles, clients, problems)


def _matches(title: Title, plays: str, cutoff: datetime) -> bool:
    if plays == "unknown":
        return title.is_played and not title.last_played
    if plays and title.is_played != (plays == "played"):
        return False
    return title.unused_since is not None and title.unused_since <= cutoff


def _sorted(titles: list[Title], sort: str) -> list[Title]:
    titles = sorted(titles, key=lambda t: (t.name.casefold(), t.stored[0][1].item_id))
    column, _, order = sort.partition("_")
    keys = {
        "name": lambda t: t.name.casefold(),
        "unused": lambda t: t.unused_since or datetime.min.replace(tzinfo=timezone.utc),
        "size": lambda t: t.size.known,
    }
    return sorted(titles, key=keys[column], reverse=order == "desc")


@router.get("/cleanup")
async def cleanup_page(
    request: Request, library_id: str = "", search: str = "", scope: PlayScope = Depends(get_scope)
):
    libraries = await libraries_db.get_all_libraries(database.get_db(), scope)
    return templates.TemplateResponse(request, "cleanup.html", {
        "active": "cleanup",
        "libraries": by_server(request, [lib for lib in libraries if lib["library_type"] not in NO_LIBRARIES_OF]),
        "library_id": library_id, "search": search,
        "unused_for": {months: t(text) for months, text in UNUSED_FOR.items()},
        "plays": {plays: t(text) for plays, text in PLAYS.items()}, "page_sizes": PAGE_SIZES,
    })


@router.get("/api/cleanup-table")
async def cleanup_table(
    request: Request, page: int = 1, page_size: int = 50, search: str = "",
    sort: Literal["name_asc", "name_desc", "unused_asc", "unused_desc", "size_asc", "size_desc"] = "size_desc",
    kind: Literal["", "Movie", "Series"] = "", library_id: str = "", unused_for: int = 12, plays: str = "", scope: PlayScope = Depends(get_scope),
):
    loaded = await _load_titles(request, scope, library_id.strip())
    if loaded is None:
        return templates.TemplateResponse(request, "partials/cleanup_loading.html", {"page": max(1, page)})
    titles, clients, problems = loaded
    unused_for = unused_for if unused_for in UNUSED_FOR else 12
    plays = plays if plays in PLAYS else ""
    cutoff = months_ago(unused_for, display_tz(request))
    wanted = search.strip().casefold()
    found = [
        title for title in titles
        if kind in ("", title.kind) and wanted in title.name.casefold() and _matches(title, plays, cutoff)
    ]
    total = Size()
    for title in found:
        total.add_all(title.size)

    page_size = max(1, min(page_size, PAGE_SIZES[-1]))
    total_pages = max(1, -(-len(found) // page_size))
    page = max(1, min(page, total_pages))
    shown = _sorted(found, sort)[(page - 1) * page_size:page * page_size]
    return templates.TemplateResponse(request, "partials/cleanup_table.html", {
        "titles": [
            (title, {number: clients[number].web_link(item_id) for number, item_id in title.item_ids.items()})
            for title in shown
        ],
        "count": len(found), "total": total, "page": page, "total_pages": total_pages,
        "problems": problems, "has_servers": bool(clients or problems), "plays": plays, "sort": sort,
        # With a search, a library or a type, that it matches nothing is no surprise
        "nothing_found": "" if wanted or library_id or kind else t(NOTHING_FOUND[plays], time=t(UNUSED_FOR[unused_for])),
    })
