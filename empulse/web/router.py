import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from enum import Enum
from urllib.parse import urlencode

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, Form
from fastapi.responses import RedirectResponse, Response
from empulse.web.servers import by_server, client_for, clients_for, clients_for_login, connections_of, has_several_servers
from empulse.app import templates
from empulse.config import settings
from empulse.emby.client import EmbyClient
from empulse.emby.server import UnknownServerError
from empulse.database import MIN_PLAY_SECONDS, get_db
from empulse.db import persons as persons_db, users as users_db, libraries as libraries_db, history as history_db, movies as movies_db, series as series_db, stats as stats_db
from empulse.db.display import get_own_choice
from empulse.db.history import ChartPart
from empulse.formatting import LIBRARY_LABELS
from empulse.i18n import mark, t
from empulse.models import PersonInfo, HistoryRecord
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.sign_in import Answers, SignIn, ask_only_server, ask_several, waiting_sign_ins
from empulse.web.auth import (
    check_origin, create_session_token, hash_token, login_limiter, COOKIE_NAME, LOCAL_ADMIN, SESSION_MAX_AGE,
)
from empulse.web.deps import admin_only, get_chart_part, get_full_scope, get_scope, is_valid_id, require_self_or_admin, require_visible
from empulse.web.display import choice_in_browser, display_defaults, display_tz, keep_language_for_login
from empulse.web.playback_import import offers_import
from empulse.web.review import review_banner

logger = logging.getLogger("empulse.router")

router = APIRouter()


@router.get("/")
async def dashboard(request: Request, scope: PlayScope = Depends(get_scope)):
    return templates.TemplateResponse(request, "dashboard.html", {
        "active": "dashboard", "review_banner": await review_banner(request, get_db()),
        "offer_import": await offers_import(request, get_db(), scope),
    })


@router.get("/history")
async def history_page(
    request: Request, stream_kind: str = "", scope: PlayScope = Depends(get_scope), part: ChartPart = Depends(get_chart_part)
):
    # For the filter, which someone who only sees their own plays does not get
    all_users = await users_db.get_all_users(get_db(), scope) if scope.is_everyone else []
    user_list = [PersonInfo(**u) for u in all_users]
    return templates.TemplateResponse(request, "history.html", {
        "active": "history", "users": user_list, "part": part, "chosen_kind": stream_kind,
        "min_minutes": MIN_PLAY_SECONDS // 60,
    })


@router.get("/users", dependencies=[Depends(admin_only)])
async def users_page(
    request: Request, sort_by: str = "plays", sort_order: str = "desc", scope: PlayScope = Depends(get_scope)
):
    if sort_by not in users_db.USER_SORT_COLUMNS:
        sort_by = "plays"
    if sort_order != "asc":
        sort_order = "desc"
    db = get_db()
    all_users = await users_db.get_all_users(db, scope, sort_by, sort_order)
    user_list = [PersonInfo(**u) for u in all_users]
    every_user = [user for person in all_users for user in person["users"]]
    # After a return to the earlier server, users of the other one stay, but they came later.
    first = {u["presence"]: u["id"] for u in sorted(every_user, key=lambda u: u["id"], reverse=True)}
    return templates.TemplateResponse(request, "users.html", {
        # With several servers, the settings show which one is not connected any more
        "server_changed": not has_several_servers(request) and "other_server" in first and first["other_server"] < first.get("present", math.inf),
        "active": "users", "users": user_list,
        "names_in_emby": {(u["username"] or "").casefold() for u in every_user if u["presence"] == "present"},
        "sort_by": sort_by, "sort_order": sort_order,
    })


@router.get("/users/{user_id}")
async def user_detail(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    db = get_db()
    user_data = await users_db.get_person(db, user_id)
    if not user_data:
        user_data = {"emby_user_id": user_id, "username": t("Unknown"), "total_plays": 0, "total_duration": 0}
    user = PersonInfo(**user_data)
    user_stats = await stats_db.get_user_stats(db, user_id)
    period = Period.last(30, display_tz(request))
    most_watched = await stats_db.get_user_most_watched(db, scope, user_id, period, limit=10)
    history_rows = await history_db.get_history_for_user(db, user_id, limit=50)
    history_list = [HistoryRecord(**r) for r in history_rows]
    return templates.TemplateResponse(request, "user.html", {
        "active": "users",
        "user": user, "user_stats": user_stats, "period": period,
        "most_watched": most_watched, "history": history_list,
    })


# TMDB numbers movies and series separately, so the same ID is a different title in each.
# Emby's own link is shown for every other type.
_TMDB_PATHS = {"Movie": "movie", "Series": "tv"}


class EmbyStatus(Enum):
    OK = "ok"
    MISSING = "missing"  # Emby answered, but does not have the item
    UNREACHABLE = "unreachable"
    NOT_CONNECTED = "not connected"  # no connected server has IDs like this


_ITEM_NOTICES = {
    EmbyStatus.MISSING: mark("This item is no longer in Emby."),
    EmbyStatus.UNREACHABLE: mark("Emby is currently unreachable."),
    EmbyStatus.NOT_CONNECTED: mark("The Emby server of this item is not connected."),
}


async def _load_item(request: Request, item_id: str, ask_emby: bool = True) -> tuple[dict, EmbyStatus]:
    """Item metadata from Emby, or the copy saved when it was last loaded."""
    cache = request.app.state.media_cache
    emby_client = client_for(request, item_id)
    status = EmbyStatus.UNREACHABLE if emby_client else EmbyStatus.NOT_CONNECTED
    if emby_client and ask_emby:
        try:
            item = await emby_client.get_item(item_id)
        except Exception as e:
            logger.warning("Could not fetch item %s: %s", item_id, type(e).__name__)
        else:
            if item:
                await cache.put_item(item_id, item)
                return item, EmbyStatus.OK
            # A single server is asked for every ID
            status = EmbyStatus.MISSING if emby_client.owns(item_id) else EmbyStatus.NOT_CONNECTED
    return await cache.get_item(item_id), status


async def _load_under_other_id(
    request: Request, scope: PlayScope, item_id: str, status: EmbyStatus,
    find_ids: Callable[[EmbyClient], Awaitable[list[str]]],
) -> tuple[dict, str] | None:
    """The same title from its own server or another connected one they may see, with the ID it has there."""
    owner = client_for(request, item_id)
    for client in sorted(clients_for(request, scope), key=lambda client: client is not owner):
        if client is owner and status is EmbyStatus.UNREACHABLE:
            continue
        try:
            other_ids = [i for i in await find_ids(client) if i != item_id and scope.may_see(i)]
        except Exception as e:
            logger.warning("Could not look for item %s under another ID: %s", item_id, type(e).__name__)
            continue
        for other_id in other_ids:
            item, other_status = await _load_item(request, other_id)
            if other_status is EmbyStatus.OK:
                return item, other_id
            if other_status is EmbyStatus.UNREACHABLE:
                break
    return None


async def _item_from_history(db, scope: PlayScope, item_id: str, as_series: bool, name: str) -> dict:
    """Rebuild basic metadata from the latest matching play, or {} if there is none."""
    if as_series and name:
        rec = await history_db.get_latest_play_of_series(db, scope, name)
    else:
        rec = await history_db.get_latest_play_of_item(db, scope, item_id)
    if not rec:
        return {}
    # The play can be of a linked user whose server is closed to them
    series_id = rec["series_id"] if scope.may_see(rec["series_id"]) else None
    item = {
        "Id": (series_id if as_series else None) or item_id,
        "Name": (name or rec.get("series_name") or rec.get("item_name") or t("Unknown")),
        "Type": "Series" if as_series else (rec.get("item_type") or ""),
        "ProductionYear": rec.get("year"),
        "SeriesName": rec.get("series_name") or "",
        "SeriesId": series_id or "",
        "ParentIndexNumber": rec.get("season_number"),
        "IndexNumber": rec.get("episode_number"),
        "RunTimeTicks": rec.get("runtime_ticks") or 0,
    }
    # Parse stream_info JSON for video/audio badges
    try:
        si = json.loads(rec.get("stream_info") or "{}")
        if si.get("video"):
            v = si["video"]
            item["_local_video"] = {
                "Codec": v.get("codec", ""),
                "Height": v.get("height"),
                "Width": v.get("width"),
            }
        if si.get("audio"):
            a = si["audio"]
            item["_local_audio"] = {
                "Codec": a.get("codec", ""),
                "Channels": a.get("channels"),
            }
    except (json.JSONDecodeError, TypeError):
        pass
    return item


@router.get("/item/{item_id}")
async def item_detail(
    request: Request, item_id: str, type: str = "", name: str = "", scope: PlayScope = Depends(get_full_scope)
):
    if not is_valid_id(item_id):
        return Response(status_code=400)
    if (forbidden := require_visible(request, scope, item_id)) is not None:
        return forbidden
    db = get_db()
    as_series = type == "series"
    if name:
        # The link can be older than the name the series has now
        name = await series_db.get_current_name(db, scope, item_id, name)

    item_data, status = await _load_item(request, item_id)
    from_history = not item_data
    if from_history:
        item_data = await _item_from_history(db, scope, item_id, as_series, name)

    if as_series:
        # The given ID can be an episode's, or one that only history can map to its series
        if from_history:
            series_id = item_data.get("Id")
        else:
            series_id = item_data.get("SeriesId") if item_data.get("Type") != "Series" else None
        if series_id and series_id != item_id:
            # A second request to a dead server would double the wait
            series_item, series_status = await _load_item(
                request, series_id, ask_emby=status is not EmbyStatus.UNREACHABLE
            )
            if series_item or from_history:
                item_data = series_item or item_data
                item_id, status = series_id, series_status

    if status is not EmbyStatus.OK:
        if as_series or item_data.get("Type") == "Series":
            title = name or item_data.get("SeriesName") or item_data.get("Name")

            async def find_ids(client: EmbyClient) -> list[str]:
                return await client.find_series(title) if title else []
        else:
            movie_key, link_id = await movies_db.find_movie(db, scope, item_id)
            version_ids = list(dict.fromkeys([link_id, *await movies_db.get_version_ids(db, movie_key)]))

            async def find_ids(client: EmbyClient) -> list[str]:
                return [version_id for version_id in version_ids if client.owns(version_id)]

        if found := await _load_under_other_id(request, scope, item_id, status, find_ids):
            (item_data, item_id), status = found, EmbyStatus.OK

    # Without an API key Emby refuses every request, which says nothing about the item
    notice = t(_ITEM_NOTICES.get(status, "")) if settings.emby_api_key else ""
    if notice and item_data:
        notice += " " + t("Showing saved details.")

    # For series/episodes, use series name for stats
    is_series = as_series or item_data.get("Type") == "Series" or bool(
        item_data.get("Type") == "Episode" and item_data.get("SeriesName"))
    series_name = name or item_data.get("SeriesName") or item_data.get("Name", "")
    series_id = item_data.get("SeriesId", "")
    poster_id = series_id if is_series and series_id else item_id
    backdrop_id = series_id if is_series and series_id else item_id

    has_series_plays = is_series
    if is_series and not as_series and item_data.get("Type") == "Episode":
        # Emby can have added the series after the episode was played without one
        latest = await history_db.get_latest_play_of_item(db, scope, item_id)
        has_series_plays = not latest or bool(latest["series_name"])

    if has_series_plays and series_name:
        play_stats = await stats_db.get_series_stats(db, scope, series_name, display_tz(request))
        user_stats = await stats_db.get_series_user_stats(db, scope, series_name) if scope.is_everyone else []
    else:
        play_stats = await stats_db.get_item_stats(db, scope, item_id, display_tz(request))
        user_stats = await stats_db.get_item_user_stats(db, scope, item_id) if scope.is_everyone else []

    # Extract metadata
    people = item_data.get("People", [])
    directors = [p["Name"] for p in people if p.get("Type") == "Director"]
    actors = [p["Name"] for p in people if p.get("Type") == "Actor"][:6]
    writers = [p["Name"] for p in people if p.get("Type") == "Writer"][:3]
    genres = item_data.get("Genres", [])
    studios = [s["Name"] for s in item_data.get("Studios", [])] if item_data.get("Studios") else []

    # Media info from MediaStreams or local fallback
    media_streams = item_data.get("MediaStreams", [])
    video_stream = next((s for s in media_streams if s.get("Type") == "Video"), {})
    audio_stream = next((s for s in media_streams if s.get("Type") == "Audio"), {})

    # Use local stream info if Emby didn't provide MediaStreams
    if not video_stream and item_data.get("_local_video"):
        video_stream = item_data["_local_video"]
    if not audio_stream and item_data.get("_local_audio"):
        audio_stream = item_data["_local_audio"]

    runtime_ticks = item_data.get("RunTimeTicks", 0)
    runtime_mins = int(runtime_ticks / 600_000_000) if runtime_ticks else 0

    # Premiere date
    premiere = item_data.get("PremiereDate", "")
    aired = premiere[:10] if len(premiere) >= 10 else ""

    # Production year fallback (show year if available and no aired date)
    year = item_data.get("ProductionYear")

    # Ratings and external links
    community_rating = item_data.get("CommunityRating")
    critic_rating = item_data.get("CriticRating")
    official_rating = item_data.get("OfficialRating", "")
    tagline = (item_data.get("Taglines") or [""])[0]
    original_title = item_data.get("OriginalTitle", "")
    external_urls = item_data.get("ExternalUrls", [])

    # ProviderIds (IMDB/TMDB) — keys are inconsistently capitalized in Emby
    provider_ids = item_data.get("ProviderIds", {})
    imdb_id = provider_ids.get("Imdb") or provider_ids.get("IMDB") or provider_ids.get("imdb", "")
    tmdb_id = provider_ids.get("Tmdb") or provider_ids.get("TMDB") or provider_ids.get("tmdb", "")
    tmdb_path = _TMDB_PATHS.get(item_data.get("Type", ""))
    tmdb_url = f"https://www.themoviedb.org/{tmdb_path}/{tmdb_id}" if tmdb_path and tmdb_id else ""

    return templates.TemplateResponse(request, "item.html", {
        "active": "",
        "item": item_data,
        "notice": notice,
        "item_id": item_id,
        "poster_id": poster_id,
        "backdrop_id": backdrop_id,
        "is_series": is_series,
        "series_name": series_name,
        "directors": directors,
        "actors": actors,
        "writers": writers,
        "genres": genres,
        "studios": studios,
        "video_stream": video_stream,
        "audio_stream": audio_stream,
        "runtime_mins": runtime_mins,
        "aired": aired,
        "year": year,
        "community_rating": community_rating,
        "critic_rating": critic_rating,
        "official_rating": official_rating,
        "tagline": tagline,
        "original_title": original_title,
        "external_urls": external_urls,
        "imdb_id": imdb_id,
        "tmdb_url": tmdb_url,
        "play_stats": play_stats,
        "user_stats": user_stats,
    })


@router.get("/graphs", dependencies=[Depends(get_scope)])  # for the selector, the charts follow on their own
async def graphs_page(request: Request):
    return templates.TemplateResponse(request, "graphs.html", {
        "active": "graphs",
    })


@router.get("/libraries")
async def libraries_page(request: Request, scope: PlayScope = Depends(get_scope)):
    db = get_db()
    all_libs = await libraries_db.get_all_libraries(db, scope)
    return templates.TemplateResponse(request, "libraries.html", {
        "active": "libraries",
        "libraries": by_server(request, all_libs),
    })


@router.get("/unwatched")
@router.get("/series/unwatched")
async def unwatched_page(
    request: Request,
    page: int = 1,
    page_size: int = 48,
    search: str = "",
    sort: str = "name_asc",
    library_id: str = "",
    scope: PlayScope = Depends(get_scope),
):
    if scope.is_everyone:
        query = urlencode({name: value for name, value in (("library_id", library_id), ("search", search)) if value})
        return RedirectResponse(f"/cleanup?{query}" if query else "/cleanup", status_code=302)
    db = get_db()
    all_libraries = await libraries_db.get_all_libraries(db, scope)
    initial_query = urlencode(
        {
            "page": max(1, page),
            "page_size": max(1, min(page_size, 100)),
            "search": search,
            "sort": sort,
            "library_id": library_id,
        }
    )

    return templates.TemplateResponse(request, "unwatched.html", {
        "active": "unwatched",
        "page": max(1, page),
        "page_size": max(1, min(page_size, 100)),
        "search": search,
        "sort": sort,
        "library_id": library_id,
        "libraries": by_server(request, all_libraries),
        "initial_query": initial_query,
    })


@router.get("/libraries/{item_type}")
async def library_detail(request: Request, item_type: str, scope: PlayScope = Depends(get_scope)):
    label = LIBRARY_LABELS.get(item_type)
    if not label:
        raise HTTPException(status_code=404)
    db = get_db()
    tz = display_tz(request)
    period = Period.last(30, tz)
    lib_stats = await stats_db.get_library_stats(db, scope, item_type, tz)
    top_items = await stats_db.get_library_top_items(db, scope, item_type, period, limit=10)
    top_users = []
    if scope.is_everyone:
        top_users = await stats_db.get_library_top_users(db, scope, item_type, period, limit=10)
    return templates.TemplateResponse(request, "library.html", {
        "active": "libraries",
        "item_type": item_type, "label": t(label), "period": period,
        "lib_stats": lib_stats, "top_items": top_items, "top_users": top_users,
    })


_LOGIN_ERRORS = {
    "invalid": mark("Invalid username or password."),
    "rate_limited": mark("Too many attempts. Please try again later."),
    "rejected": mark("Request rejected."),
    "expired": mark("Please sign in again."),
    "emby_down": mark("Emby is unavailable right now. Try again later."),
    # For every name, also one that is on no server
    "partly_down": mark("Sign-in failed. Check your username and password, or try again later: Emby is not fully available."),
    "unknown_server": mark("Empulse cannot tell which Emby server this is. Ask an admin to check EMBY_API_KEY."),
    "disabled": mark("Your account has not been enabled yet. Ask an admin to enable it."),
}


def _login_page(request: Request, **context) -> Response:
    return templates.TemplateResponse(request, "login.html", {
        "active": "",
        "has_fallback": bool(settings.auth_password),
        "auth_configured": bool(settings.auth_password or settings.emby_api_key),
        **context,
    })


def _refuse_login(error: str) -> Response:
    return RedirectResponse(f"/login?error={error}", status_code=302)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/login")
async def login_page(request: Request, error: str = ""):
    return _login_page(request, error=t(_LOGIN_ERRORS.get(error, "")))


@router.post("/login")
async def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    choice: str = Form(""),
    server: str = Form(""),
):
    if not check_origin(request):
        return _refuse_login("rejected")
    if choice:
        chosen = waiting_sign_ins.take(choice, int(server) if server.isdecimal() and len(server) < 5 else None)
        return await _open_session(request, chosen) if chosen else _refuse_login("expired")

    username = username.strip()  # or spaces would get around the lock of an account
    ip = _client_ip(request)
    servers = clients_for_login(request)
    unlocked = [position for position in servers or [None] if not login_limiter.is_limited(ip, username, position)]
    if not unlocked:
        return _refuse_login("rate_limited")
    if not password:
        return _refuse_login("invalid")

    if not username or not servers:
        answers = Answers()
    elif has_several_servers(request):
        answers = await ask_several(get_db(), {position: servers[position] for position in unlocked}, username, password)
    else:
        answers = await ask_only_server(servers[0], username, password)
    if answers.accepted:
        login_limiter.reset_account(username, answers.accepted)
        await login_limiter.record_accepted_elsewhere(username, password, answers.refused)
        return await _sign_in(request, answers.accepted)

    # Emby has the say about a user while it answers. As bytes, because it refuses strings with umlauts
    if (settings.auth_password and (not username or not servers or answers.problems)
            and hmac.compare_digest(password.encode(), settings.auth_password.encode())):
        login_limiter.reset_account(username, unlocked)
        return await _open_session(request, None, username)

    error = _login_error(answers, has_several_servers(request))
    checked = [position for position in unlocked if settings.auth_password or position not in answers.problems]
    if checked and error != "unknown_server":  # which accepted the password before, so there it is no failed attempt
        login_limiter.record(ip, username, checked)
    return _refuse_login(error)


def _login_error(answers: Answers, are_several: bool) -> str:
    if not answers.problems:
        return "invalid"
    if are_several:
        return "partly_down"
    return "unknown_server" if isinstance(answers.problems[0], UnknownServerError) else "emby_down"


async def _sign_in(request: Request, accepted: dict[int, SignIn]) -> Response:
    """Sign in on the servers that accepted the password. Only if they are several persons, someone has to choose."""
    db = get_db()
    persons: dict[str, SignIn] = {}
    for _, sign_in in sorted(accepted.items()):
        if await _store_and_check(sign_in):
            # The first server comes first, where they can be an admin
            persons.setdefault((await persons_db.get_user_ids(db, sign_in.user_id))[0], sign_in)
    if not persons:
        return _refuse_login("disabled")
    if len(persons) == 1:
        return await _open_session(request, *persons.values())
    offered = list(persons.values())
    names = {sign_in.position: connections_of(request).name_at(sign_in.position) for sign_in in offered}
    return _login_page(request, servers=names, choice=waiting_sign_ins.add(offered))


async def _store_and_check(sign_in: SignIn, last_seen: str | None = None) -> bool:
    """Store what Emby said about them. False if they may not use Empulse."""
    db = get_db()
    await users_db.upsert_user(db, {
        "emby_user_id": sign_in.user_id,
        "username": sign_in.username,
        "is_admin": 1 if sign_in.is_admin else 0,
        "thumb_url": None,
        "last_seen": last_seen,
        "server_id": sign_in.server_id,
        "is_first_server": sign_in.position == 0,
    })
    if sign_in.is_admin:
        await users_db.set_user_enabled(db, sign_in.user_id, True)
    return await users_db.is_user_enabled(db, sign_in.user_id)


async def _open_session(request: Request, sign_in: SignIn | None, fallback_name: str = "") -> Response:
    """Without *sign_in*, for the local admin password."""
    now = datetime.now(timezone.utc)
    # Before any session is written (E-6). The second time stores when they were last seen, and after a choice an
    # admin may have disabled them meanwhile
    if sign_in and not await _store_and_check(sign_in, now.isoformat()):
        return _refuse_login("disabled")

    role = "admin" if not sign_in or sign_in.is_admin else "viewer"
    token = create_session_token(settings.secret_key, sign_in.user_id if sign_in else LOCAL_ADMIN, role)
    ip = _client_ip(request)
    db = get_db()
    await db.execute(
        """INSERT INTO login_sessions
           (token_hash, emby_user_id, username, role, created_at, expires_at, ip_address, user_agent)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            hash_token(token),
            sign_in.user_id if sign_in else None,
            sign_in.username if sign_in else fallback_name or "Admin",
            role,
            now.isoformat(),
            (now + timedelta(seconds=SESSION_MAX_AGE)).isoformat(),
            ip,
            request.headers.get("user-agent", "")[:256],
        ],
    )
    await db.commit()

    login_limiter.reset(ip)
    response = RedirectResponse("/", status_code=302)
    response.set_cookie(
        COOKIE_NAME, token,
        httponly=True, samesite="lax", max_age=SESSION_MAX_AGE,
        secure=request.url.scheme == "https",
    )
    choice = await get_own_choice(db, sign_in.user_id) if sign_in else choice_in_browser(request)
    keep_language_for_login(response, choice["language"])
    return response


@router.post("/logout")
async def logout(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db = get_db()
        await db.execute(
            "UPDATE login_sessions SET revoked = 1 WHERE token_hash = ?",
            [hash_token(token)],
        )
        await db.commit()
    response = RedirectResponse("/login", status_code=302)
    response.delete_cookie(COOKIE_NAME)
    return response


@dataclass(frozen=True)
class SettingsView:
    """Whitelist of settings safe to expose to the settings template (I-2).

    Never carries secrets (secret_key, emby_api_key, auth_password)."""
    poll_interval: int

    @classmethod
    def from_settings(cls) -> "SettingsView":
        return cls(poll_interval=settings.poll_interval)


@router.get("/settings", dependencies=[Depends(admin_only)])
async def settings_page(request: Request):
    db = get_db()
    server_info = await libraries_db.get_server_info(db)
    connections = connections_of(request)
    update_checker = getattr(request.app.state, "update_checker", None)
    update_info = update_checker.info if update_checker else None
    return templates.TemplateResponse(request, "settings.html", {
        "active": "settings",
        "settings": SettingsView.from_settings(), "server_info": server_info,
        "servers": await connections.status() if connections else [],
        "display_defaults": display_defaults(request),
        "update_info": update_info,
        "update_check_enabled": bool(update_checker),
    })
