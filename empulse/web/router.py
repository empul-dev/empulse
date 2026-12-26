import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from enum import Enum
from urllib.parse import urlencode

import hmac
import httpx

from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import RedirectResponse
from empulse.web.servers import by_server, client_for, client_for_login, clients_for, connections_of, has_several_servers
from empulse.app import templates
from empulse.config import settings
from empulse.emby.client import EmbyClient
from empulse.emby.server import UnknownServerError
from empulse.database import get_db
from empulse.db import users as users_db, libraries as libraries_db, history as history_db, movies as movies_db, series as series_db, stats as stats_db
from empulse.models import PersonInfo, HistoryRecord
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.web.auth import (
    create_session_token, hash_token, COOKIE_NAME, SESSION_MAX_AGE,
)
from empulse.web.deps import admin_only, display_tz, get_full_scope, get_scope, require_self_or_admin, require_visible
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
async def history_page(request: Request, scope: PlayScope = Depends(get_scope)):
    # For the filter, which someone who only sees their own plays does not get
    all_users = await users_db.get_all_users(get_db(), scope) if scope.is_everyone else []
    user_list = [PersonInfo(**u) for u in all_users]
    return templates.TemplateResponse(request, "history.html", {
        "active": "history", "users": user_list,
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
        user_data = {"emby_user_id": user_id, "username": "Unknown", "total_plays": 0, "total_duration": 0}
    user = PersonInfo(**user_data)
    user_stats = await stats_db.get_user_stats(db, user_id)
    most_watched = await stats_db.get_user_most_watched(
        db, scope, user_id, Period.last(30, display_tz(request)), limit=10
    )
    history_rows = await history_db.get_history_for_user(db, user_id, limit=50)
    history_list = [HistoryRecord(**r) for r in history_rows]
    return templates.TemplateResponse(request, "user.html", {
        "active": "users",
        "user": user, "user_stats": user_stats,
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
    EmbyStatus.MISSING: "This item is no longer in Emby.",
    EmbyStatus.UNREACHABLE: "Emby is currently unreachable.",
    EmbyStatus.NOT_CONNECTED: "The Emby server of this item is not connected.",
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
            other_ids = [i for i in await find_ids(client) if i != item_id]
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
        "Name": (name or rec.get("series_name") or rec.get("item_name") or "Unknown"),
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
    notice = _ITEM_NOTICES.get(status) if settings.emby_api_key else None
    if notice and item_data:
        notice += " Showing saved details."

    # For series/episodes, use series name for stats
    is_series = as_series or item_data.get("Type") in ("Series", "Episode")
    series_name = name or item_data.get("SeriesName") or item_data.get("Name", "")
    series_id = item_data.get("SeriesId", "")
    poster_id = series_id if is_series and series_id else item_id
    backdrop_id = series_id if is_series and series_id else item_id

    if is_series and series_name:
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
    db = get_db()
    type_labels = {"Movie": "Movies", "Episode": "TV Shows", "Audio": "Music"}
    label = type_labels.get(item_type, item_type)
    tz = display_tz(request)
    lib_stats = await stats_db.get_library_stats(db, scope, item_type, tz)
    top_items = await stats_db.get_library_top_items(db, scope, item_type, Period.last(30, tz), limit=10)
    top_users = []
    if scope.is_everyone:
        top_users = await stats_db.get_library_top_users(db, scope, item_type, Period.last(30, tz), limit=10)
    return templates.TemplateResponse(request, "library.html", {
        "active": "libraries",
        "item_type": item_type, "label": label,
        "lib_stats": lib_stats, "top_items": top_items, "top_users": top_users,
    })


_LOGIN_ERRORS = {
    "invalid": "Invalid username or password.",
    "rate_limited": "Too many attempts. Please try again later.",
    "rejected": "Request rejected.",
    "no_server": "Choose a server.",
    "emby_down": "Emby server is unavailable. Try the local admin password.",
    "unknown_server": "Empulse cannot tell which Emby server this is. Ask an admin to check EMBY_API_KEY.",
    "disabled": "Your account has not been enabled yet. Ask an admin to enable it.",
}


@router.get("/login")
async def login_page(request: Request, error: str = "", server: str = ""):
    error_msg = _LOGIN_ERRORS.get(error, "")
    has_fallback = bool(settings.auth_password)
    auth_configured = bool(settings.auth_password or settings.emby_api_key)
    return templates.TemplateResponse(request, "login.html", {
        "active": "", "error": error_msg,
        "has_fallback": has_fallback,
        "auth_configured": auth_configured,
        "servers": connections_of(request).login_servers() if has_several_servers(request) else {},
        "chosen": server,
    })


@router.post("/login")
async def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    server: str = Form(""),
):
    from empulse.web.auth import login_limiter, check_origin

    client_ip = request.client.host if request.client else "unknown"

    if not check_origin(request):
        return RedirectResponse("/login?error=rejected", status_code=302)

    emby_client = client_for_login(request, server)
    is_first_server = emby_client is getattr(request.app.state, "emby_client", None)
    if not emby_client or not has_several_servers(request):
        server = ""

    def refuse(error: str) -> RedirectResponse:
        return RedirectResponse(f"/login?error={error}" + (f"&server={server}" if server else ""), status_code=302)

    def refuse_attempt() -> RedirectResponse:
        is_undecided = username and not server and has_several_servers(request)
        if settings.auth_password or not is_undecided:  # else nobody checked the password
            login_limiter.record(client_ip, username, server)
        return refuse("no_server" if is_undecided else "invalid")

    if login_limiter.is_limited(client_ip, username, server):
        return refuse("rate_limited")

    if not password:
        return refuse("invalid")

    user_id = None
    server_id = None
    display_name = None
    role = None

    # Try Emby authentication first
    emby_down = False
    unknown_server = False
    if emby_client and username:
        try:
            result = await emby_client.authenticate_user(username, password)
            if result:
                user_id = result["user_id"]
                server_id = result.get("server_id")
                display_name = result["username"]
                role = "admin" if result["is_admin"] and is_first_server else "viewer"
            else:
                # Bad credentials via Emby
                return refuse_attempt()
        except UnknownServerError as e:
            logger.error("Login refused: %s", e)
            unknown_server = True
        except httpx.HTTPStatusError as e:
            logger.error(f"Emby auth error: {e}")
            emby_down = True
        except (httpx.RequestError, ValueError) as e:  # also the error page of a proxy
            logger.warning("Emby unavailable for auth, trying fallback: %s", type(e).__name__)
            emby_down = True

    # Fallback: AUTH_PASSWORD (works when Emby is down or no username given)
    if user_id is None and settings.auth_password:
        # As bytes, because it refuses strings with umlauts
        if hmac.compare_digest(password.encode(), settings.auth_password.encode()):
            user_id = "__admin__"
            display_name = username or "Admin"
            role = "admin"
        elif not emby_down and not unknown_server:
            # Password didn't match fallback, and Emby wasn't tried / didn't error
            return refuse_attempt()

    if user_id is None and unknown_server:
        # Maybe refused before Emby saw the password, so this can be a guess of the fallback
        if server and settings.auth_password:
            login_limiter.record(client_ip, username, server)
        # A single server accepted the password before, so there it is no failed attempt
        return refuse("unknown_server")

    # If Emby was down and fallback password didn't match
    if user_id is None and emby_down:
        if settings.auth_password:
            return refuse_attempt()
        return refuse("emby_down")

    if user_id is None:
        return refuse_attempt()

    # Create session token and DB entry
    token = create_session_token(settings.secret_key, user_id, role)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=SESSION_MAX_AGE)

    db = get_db()

    # Upsert user and verify the account is enabled BEFORE writing any session
    # row (E-6): a disabled user must never get a persisted session, not even
    # transiently between INSERT and a compensating DELETE.
    if user_id != "__admin__":
        await users_db.upsert_user(db, {
            "emby_user_id": user_id,
            "username": display_name,
            "is_admin": 1 if role == "admin" else 0,
            "thumb_url": None,
            "last_seen": now.isoformat(),
            "server_id": server_id,
            "is_first_server": is_first_server,
        })
        # Emby admins are auto-enabled
        if role == "admin":
            await users_db.set_user_enabled(db, user_id, True)
        # Check if user account is enabled
        if not await users_db.is_user_enabled(db, user_id):
            await db.commit()  # persist the upsert; no session was created
            return refuse("disabled")

    await db.execute(
        """INSERT INTO login_sessions
           (token_hash, emby_user_id, username, role, created_at, expires_at, ip_address, user_agent)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            hash_token(token),
            user_id if user_id != "__admin__" else None,
            display_name,
            role,
            now.isoformat(),
            expires.isoformat(),
            client_ip,
            request.headers.get("user-agent", "")[:256],
        ],
    )

    await db.commit()

    login_limiter.reset(client_ip, username, server)
    response = RedirectResponse("/", status_code=302)
    response.set_cookie(
        COOKIE_NAME, token,
        httponly=True, samesite="lax", max_age=SESSION_MAX_AGE,
        secure=request.url.scheme == "https",
    )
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
        "update_info": update_info,
        "update_check_enabled": bool(update_checker),
    })
