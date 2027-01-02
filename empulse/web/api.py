import asyncio
import csv
import functools
import hashlib
import io
import json
import logging
import math
import time
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from empulse.web.servers import SERVER_COOKIE, choosable_servers, client_for, client_for_server, clients_for, connections_of
from empulse.app import templates
from empulse.config import settings
from empulse.database import get_db
from empulse.db import history as history_db, stats as stats_db, users as users_db
from empulse.db.cached import remember
from empulse.db.history import ChartPart
from empulse.db.display import CHOICES, save_display_settings, save_own_choice
from empulse.emby import cache as emby_cache
from empulse.emby.answers import gather_answers
from empulse.emby.client import EmbyImageError
from empulse.formatting import LIBRARY_LABELS, type_label
from empulse.i18n import language, message_of, t
from empulse.models import SessionInfo, HistoryRecord
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.safe_write import ChangeError
from empulse.web.deps import (
    get_chart_part,
    admin_only,
    get_full_scope,
    get_period,
    get_filtered_scope,
    get_scope,
    is_valid_id,
    require_self_or_admin,
    require_visible,
)
from empulse.web.auth import LOCAL_ADMIN
from empulse.web.display import choice_dialog, display_defaults, keep_choice_in_browser, keep_language_for_login
from empulse.web.poster_cache import POSTER_WIDTH
from empulse.web.unwatched import fetch_unwatched_items

# SVG placeholder for missing images (film icon on dark background)
_PLACEHOLDER_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450" viewBox="0 0 300 450">'
    b'<rect width="300" height="450" rx="8" fill="#1a1a2e"/>'
    b'<g transform="translate(110,175)" fill="none" stroke="#444" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">'
    b'<rect x="4" y="4" width="72" height="72" rx="8"/>'
    b'<path d="M24 4v72M56 4v72M4 28h72M4 52h72"/>'
    b"</g>"
    b"</svg>"
)


def _placeholder_response(cache_control: str) -> Response:
    """Return a placeholder SVG for missing/broken images."""
    return Response(
        content=_PLACEHOLDER_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": cache_control},
    )


# Curated gradient pairs for user avatars (from, to)
_AVATAR_GRADIENTS = [
    ("#f59e0b", "#f97316"),  # amber -> orange
    ("#fb923c", "#f97316"),  # soft orange -> orange
    ("#f97316", "#ef4444"),  # orange -> red
    ("#fb7185", "#f97316"),  # rose -> orange
    ("#f59e0b", "#ef4444"),  # amber -> red
    ("#f97316", "#ea580c"),  # orange -> deep orange
    ("#fdba74", "#f97316"),  # light amber -> orange
    ("#fca5a5", "#f97316"),  # soft coral -> orange
    ("#fb7185", "#ef4444"),  # rose -> red
    ("#fbbf24", "#fb7185"),  # golden amber -> coral
]


def _generate_user_avatar(user_id: str, initial: str) -> bytes:
    """Generate a personalized SVG avatar with gradient background and initial."""
    idx = int(hashlib.md5(user_id.encode(), usedforsecurity=False).hexdigest(), 16) % len(_AVATAR_GRADIENTS)
    c1, c2 = _AVATAR_GRADIENTS[idx]
    letter = (initial or "?")[0].upper()
    grad_id = f"g{idx}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200" viewBox="0 0 200 200">'
        f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{c1}"/>'
        f'<stop offset="100%" stop-color="{c2}"/>'
        f"</linearGradient></defs>"
        f'<rect width="200" height="200" fill="url(#{grad_id})"/>'
        f'<text x="100" y="100" dy=".35em" text-anchor="middle"'
        f' font-family="system-ui,-apple-system,sans-serif" font-size="90" font-weight="600"'
        f' fill="rgba(255,255,255,0.9)">{letter}</text>'
        f"</svg>"
    ).encode()


logger = logging.getLogger("empulse.api")
router = APIRouter()


def cached_response(handler: Callable) -> Callable:
    """Remember the finished response of a chart or of the diary, for each combination of arguments.

    What depends on who is asking must be one of them, like the scope. The language is always part of it."""

    @functools.wraps(handler)
    async def wrapper(*args, **kwargs) -> Response:
        key = (handler.__name__, language(), args, tuple(sorted(kwargs.items())))
        response = await remember(get_db(), key, lambda: handler(*args, **kwargs))
        # A new one each time, since middleware changes the headers
        return Response(response.body, media_type=response.media_type)

    return wrapper


@router.get("/now-playing")
async def now_playing(request: Request, scope: PlayScope = Depends(get_scope)):
    sessions = []
    state_tracker = getattr(request.app.state, "state_tracker", None)
    if state_tracker:
        sessions = [
            SessionInfo(**s) for s in state_tracker.get_all_sessions()
            if scope.includes(s.get("user_id"), s.get("server_id"))
        ]
    return templates.TemplateResponse(
        request,
        "partials/now_playing.html",
        {
            "sessions": sessions,
            "now": datetime.now(timezone.utc).isoformat(),
        },
    )


@router.post("/sessions/{session_key:path}/stop")
async def stop_session(session_key: str, request: Request):
    """Stop an active Emby playback session. Admin only."""
    user = getattr(request.state, "user", None)
    if not user or user.role != "admin":
        return JSONResponse({"error": t("Admin access required")}, status_code=403)

    state_tracker = getattr(request.app.state, "state_tracker", None)
    if not state_tracker:
        return JSONResponse({"error": t("State tracker unavailable")}, status_code=503)

    sessions = state_tracker.get_all_sessions()
    target = None
    for s in sessions:
        if s.get("session_key") == session_key:
            target = s
            break

    if not target:
        return JSONResponse({"error": t("Session not found")}, status_code=404)

    emby_session_id = target.get("emby_session_id")
    if not emby_session_id:
        return JSONResponse({"error": t("No Emby session ID available")}, status_code=400)

    emby_client = client_for_server(request, target.get("server_id"))
    if not emby_client:
        return JSONResponse({"error": t("Emby is unavailable right now. Try again later.")}, status_code=503)

    success = await emby_client.stop_session(emby_session_id)
    if success:
        return JSONResponse({"ok": True, "message": "Stop command sent"})
    return JSONResponse(
        {"error": t("Emby did not stop the stream")}, status_code=502
    )


VALID_METRICS = {"plays", "duration"}


def _validate_metric(metric: str) -> str:
    return metric if metric in VALID_METRICS else "plays"


def _render_update_status(request: Request):
    update_checker = getattr(request.app.state, "update_checker", None)
    return templates.TemplateResponse(
        request,
        "partials/update_status.html",
        {
            "update_info": update_checker.info if update_checker else None,
            "update_check_enabled": bool(update_checker),
        },
    )


@router.get("/stats-cards")
async def stats_cards(
    request: Request,
    scope: PlayScope = Depends(get_scope),
    period: Period = Depends(get_period),
    metric: str = "plays",
):
    metric = _validate_metric(metric)
    try:
        return await _stats_cards(request, scope, period, metric)
    except Exception:
        logger.exception("stats-cards error")
        return HTMLResponse('<p class="empty-state">' + t("An internal error occurred.") + "</p>")


async def _stats_cards(request: Request, scope: PlayScope, period: Period, metric: str):
    db = get_db()

    most_watched_movies = await stats_db.get_most_watched_movies(
        db, scope, limit=5, period=period, metric=metric
    )
    # Ranked by the number of users, so without others these say the same as the most watched
    most_popular_movies = most_popular_shows = most_active_users = None
    if scope.is_everyone:
        most_popular_movies = await stats_db.get_most_popular_movies(db, scope, limit=5, period=period)
        most_popular_shows = await stats_db.get_most_popular_shows(db, scope, limit=5, period=period)
        most_active_users = await stats_db.get_top_users(db, scope, limit=5, period=period, metric=metric)
    most_watched_shows = await stats_db.get_most_watched_shows(
        db, scope, limit=5, period=period, metric=metric
    )
    recently_watched = await stats_db.get_recently_watched(db, scope, limit=5)
    most_active_platforms = await stats_db.get_most_active_platforms(
        db, scope, limit=5, period=period, metric=metric
    )
    most_active_libraries = await stats_db.get_most_active_libraries(
        db, scope, limit=5, period=period, metric=metric
    )

    # Format recently watched display titles
    for item in recently_watched:
        if (
            item.get("series_name")
            and item.get("season_number") is not None
            and item.get("episode_number") is not None
        ):
            item["display_title"] = (
                f"{item['series_name']} - S{item['season_number']:02d}E{item['episode_number']:02d}"
            )
        elif item.get("item_name") and item.get("year"):
            item["display_title"] = f"{item['item_name']} ({item['year']})"
        else:
            item["display_title"] = item.get("item_name") or t("Unknown")

    # Map library types to readable names
    for lib in most_active_libraries:
        lib["label"] = type_label(lib["item_type"])
        lib["has_page"] = lib["item_type"] in LIBRARY_LABELS

    return templates.TemplateResponse(
        request,
        "partials/stats_cards.html",
        {
            "most_watched_movies": most_watched_movies,
            "most_popular_movies": most_popular_movies,
            "most_watched_shows": most_watched_shows,
            "most_popular_shows": most_popular_shows,
            "recently_watched": recently_watched,
            "most_active_users": most_active_users,
            "most_active_platforms": most_active_platforms,
            "most_active_libraries": most_active_libraries,
            "days": period.days,
            "metric": metric,
        },
    )


@router.get("/history-table")
async def history_table(
    request: Request,
    page: int = 1,
    search: str = "",
    user_id: str = "",
    item_type: str = "",
    play_method: str = "",
    stream_kind: str = "",
    sort_by: str = "date",
    sort_order: str = "desc",
    scope: PlayScope = Depends(get_filtered_scope),
    part: ChartPart = Depends(get_chart_part),
):
    db = get_db()
    page = max(1, page)
    search = search[:256]
    per_page = 50
    offset = (page - 1) * per_page

    rows = await history_db.get_history(
        db,
        scope,
        limit=per_page,
        offset=offset,
        item_type=item_type or None,
        play_method=play_method or None,
        stream_kind=stream_kind or None,
        search=search or None,
        sort_by=sort_by,
        sort_order=sort_order,
        part=part,
    )
    total = await history_db.get_history_count(
        db,
        scope,
        item_type=item_type or None,
        play_method=play_method or None,
        stream_kind=stream_kind or None,
        search=search or None,
        part=part,
    )
    records = [HistoryRecord(**r) for r in rows]
    total_pages = max(1, (total + per_page - 1) // per_page)

    # Build filter params for pagination links (URL-encoded)
    filter_params = ""
    if user_id:
        filter_params += f"&user_id={quote(user_id)}"
    if item_type:
        filter_params += f"&item_type={quote(item_type)}"
    if play_method:
        filter_params += f"&play_method={quote(play_method)}"
    if stream_kind:
        filter_params += f"&stream_kind={quote(stream_kind)}"
    if search:
        filter_params += f"&search={quote(search)}"
    if sort_by != "date":
        filter_params += f"&sort_by={quote(sort_by)}"
    if sort_order != "desc":
        filter_params += f"&sort_order={quote(sort_order)}"
    if part.parameters:
        filter_params += "&" + urlencode(part.parameters, doseq=True)

    return templates.TemplateResponse(
        request,
        "partials/history_table.html",
        {
            "records": records,
            "page": page,
            "total_pages": total_pages,
            "filter_params": filter_params,
            "sort_by": sort_by,
            "sort_order": sort_order,
        },
    )


@router.get("/history-detail/{history_id}")
async def history_detail(request: Request, history_id: int, scope: PlayScope = Depends(get_full_scope)):
    db = get_db()
    row = await history_db.get_history_by_id(db, history_id)
    # Asked first, so that a missing play and one of someone else get the same answer
    if (forbidden := require_self_or_admin(request, scope, (row or {}).get("user_id") or "")) is not None:
        return forbidden
    if not row:
        return HTMLResponse('<p class="empty-state">' + t("Record not found") + "</p>")

    record = HistoryRecord(**row)
    try:
        info = json.loads(record.stream_info) if record.stream_info else {}
    except (json.JSONDecodeError, TypeError):
        info = {}
    if record.stream_kind == "DirectPlay":
        info.pop("transcode", None)  # as on the cards, see describe_stream

    return templates.TemplateResponse(
        request,
        "partials/history_detail.html",
        {
            "record": record,
            "info": info,
        },
    )


@router.delete("/history/{history_id}", dependencies=[Depends(admin_only)])
async def delete_history(history_id: int):
    db = get_db()
    deleted = await history_db.delete_history(db, history_id)
    if not deleted:
        return Response(status_code=404)
    return Response(status_code=204)


EXPORT_FIELDS = [
    "started_at",
    "stopped_at",
    "user_name",
    "item_name",
    "series_name",
    "item_type",
    "duration_seconds",
    "percent_complete",
    "play_method",
    "client",
    "device_name",
    "ip_address",
    "stream_kind",
]
EXPORT_MAX_ROWS = 10_000
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")


def _csv_value(value: object) -> object:
    """Players name themselves, so a name can be a formula. Behind an apostrophe, spreadsheets take it for text."""
    return f"'{value}" if isinstance(value, str) and value.startswith(_FORMULA_STARTS) else value


@router.get("/export/history")
async def export_history(
    request: Request,
    format: str = "csv",
    item_type: str = "",
    play_method: str = "",
    stream_kind: str = "",
    search: str = "",
    scope: PlayScope = Depends(get_filtered_scope),
    part: ChartPart = Depends(get_chart_part),
):
    db = get_db()
    search = search[:256]
    rows = await history_db.get_history(
        db,
        scope,
        limit=EXPORT_MAX_ROWS,
        offset=0,
        item_type=item_type or None,
        play_method=play_method or None,
        stream_kind=stream_kind or None,
        search=search or None,
        sort_by="date",
        sort_order="desc",
        part=part,
    )

    if format == "json":
        data = [{k: r.get(k) for k in EXPORT_FIELDS} for r in rows]
        content = json.dumps(data, indent=2)
        return Response(
            content=content,
            media_type="application/json",
            headers={
                "Content-Disposition": "attachment; filename=empulse_history.json"
            },
        )

    # CSV (default)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=EXPORT_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: _csv_value(r.get(k, "")) for k in EXPORT_FIELDS})

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=empulse_history.csv"},
    )


AVATAR_SECONDS = 3600
MAX_AVATARS = 1000
IMAGE_WARNING_INTERVAL = 60  # one page load during an outage can fail dozens of times
_last_image_warning = -math.inf


def _warn_image_failed(item_id: str, error: EmbyImageError) -> None:
    global _last_image_warning
    now = time.monotonic()
    if now - _last_image_warning < IMAGE_WARNING_INTERVAL:
        return
    _last_image_warning = now
    logger.warning(
        "Emby image request failed for %s: %s (further failures are not logged for %ds)",
        item_id, error, IMAGE_WARNING_INTERVAL,
    )


def _image_response(content: bytes, content_type: str, max_age: int = 86400) -> Response:
    # Private, because a proxy that keeps it would give it to people who may not see it
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": f"private, max-age={max_age}"},
    )


async def _cached_emby_image(request: Request, item_id: str, kind: str, width: int, placeholder: bool = True) -> Response:
    """Serve an item image from Emby, falling back to a saved copy of any age."""
    def missing(cache_control: str) -> Response:
        return _placeholder_response(cache_control) if placeholder else Response(status_code=404, headers={"Cache-Control": cache_control})

    cache = request.app.state.media_cache
    emby_client = client_for(request, item_id)
    saved = await cache.get_image(kind, item_id, width)
    if not emby_client and not saved:
        return missing("no-store")
    if saved and (saved.fresh or not emby_client):
        return _image_response(saved.content, saved.content_type)

    unreachable = False
    try:
        # With a copy at hand, don't let a page full of posters wait for a dead server
        image = await (emby_client.get_item_image(item_id, kind, width, retries=0, timeout=3) if saved
                       else emby_client.get_item_image(item_id, kind, width))
    except EmbyImageError as e:
        _warn_image_failed(item_id, e)
        image, unreachable = None, True

    if image:
        await cache.put_image(kind, item_id, width, *image)
        return _image_response(*image)
    if not unreachable:
        logger.debug("Emby has no %s image for %s", kind, item_id)
    if saved:
        # Short browser caching, so the current image returns soon after Emby does
        return _image_response(saved.content, saved.content_type, max_age=300)
    return missing("no-store" if unreachable else "public, max-age=300")


@router.get("/img/{item_id}")
async def image_proxy(
    request: Request, item_id: str, w: int = 150, placeholder: bool = True, scope: PlayScope = Depends(get_full_scope)
):
    """Proxy Emby item images so the API key stays server-side. Without *placeholder*, a missing one is a 404."""
    if not is_valid_id(item_id):
        return Response(content=b"", status_code=400)
    if (forbidden := require_visible(request, scope, item_id)) is not None:
        return forbidden
    max_width = max(20, min(w, 600))

    # Serve from poster cache for poster-wall-sized requests
    if max_width <= POSTER_WIDTH:
        poster_cache = getattr(request.app.state, "poster_cache", None)
        if poster_cache:
            cached = poster_cache.get_image(item_id)
            if cached:
                return _image_response(*cached)

    return await _cached_emby_image(request, item_id, "Primary", max_width, placeholder)


@router.get("/img/backdrop/{item_id}")
async def backdrop_proxy(request: Request, item_id: str, scope: PlayScope = Depends(get_full_scope)):
    """Proxy Emby item backdrop images."""
    if not is_valid_id(item_id):
        return Response(content=b"", status_code=400)
    if (forbidden := require_visible(request, scope, item_id)) is not None:
        return forbidden
    return await _cached_emby_image(request, item_id, "Backdrop", 1280)


@router.get("/img/user/{user_id}")
async def user_image_proxy(
    request: Request, user_id: str, name: str = Query(""), scope: PlayScope = Depends(get_full_scope)
):
    """Proxy Emby user images, with generated avatar fallback."""
    if not is_valid_id(user_id):
        return Response(content=b"", status_code=400)
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    try:
        client = client_for(request, user_id)
        image = None
        if client:
            image = await emby_cache.remember_for(
                request.app, ("avatar", user_id), AVATAR_SECONDS,
                lambda: client.get_user_image(user_id, 80),
                limit=MAX_AVATARS,
            )
    except EmbyImageError as e:
        _warn_image_failed(user_id, e)
        image = None
    if image:
        return _image_response(*image)
    initial = name[:1] if name else "?"
    return _image_response(_generate_user_avatar(user_id, initial), "image/svg+xml")


@router.get("/charts/daily-plays")
@cached_response
async def chart_daily_plays(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_per_day(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-type")
@cached_response
async def chart_plays_by_type(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_type(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-platform")
@cached_response
async def chart_plays_by_platform(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_most_active_platforms(db, scope, limit=10, period=period)
    return JSONResponse(rows)


@router.get("/charts/user/{user_id}/daily-plays")
async def chart_user_daily_plays(
    request: Request, user_id: str, period: Period = Depends(get_period), scope: PlayScope = Depends(get_full_scope)
):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    db = get_db()
    rows = await stats_db.get_user_plays_per_day(db, user_id, period=period)
    return JSONResponse(rows)


@router.get("/charts/user/{user_id}/by-type")
async def chart_user_by_type(
    request: Request, user_id: str, period: Period = Depends(get_period), scope: PlayScope = Depends(get_full_scope)
):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    db = get_db()
    rows = await stats_db.get_user_plays_by_type(db, user_id, period=period)
    return JSONResponse(rows)


@router.get("/charts/library/{item_type}/daily-plays")
@cached_response
async def chart_library_daily_plays(
    item_type: str, scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)
):
    db = get_db()
    rows = await stats_db.get_library_plays_per_day(db, scope, item_type, period=period)
    return JSONResponse(rows)


@router.get("/recently-added")
async def recently_added(
    request: Request, limit: int = 10, item_type: str = "", scope: PlayScope = Depends(get_scope)
):
    clients = clients_for(request, scope)
    if not clients:
        return templates.TemplateResponse(
            request,
            "partials/recently_added.html",
            {
                "items": [],
            },
        )
    limit = max(1, min(limit, 20))
    try:
        pages = await gather_answers(
            emby_cache.get_recently_added(client, limit=limit, item_type=item_type) for client in clients
        )
        # Another server can have replaced the only one since someone signed in. The IDs tell
        items = [item for page in pages for item in page if scope.may_see(str(item.get("Id") or ""))]
        if len(pages) > 1:
            items.sort(key=lambda item: item.get("DateCreated") or "", reverse=True)
            items = items[:limit]
    except Exception as e:
        logger.error(f"Recently added fetch failed: {e}")
        items = []
    return templates.TemplateResponse(
        request,
        "partials/recently_added.html",
        {
            "items": items,
        },
    )


@router.get("/unwatched")
@router.get("/unwatched-series")
async def unwatched_items(
    request: Request,
    page: int = 1,
    page_size: int = 48,
    search: str = "",
    sort: str = "name_asc",
    library_id: str = "",
    scope: PlayScope = Depends(get_scope),
):
    data = await fetch_unwatched_items(
        request,
        scope,
        page=page,
        page_size=page_size,
        search=search,
        sort=sort,
        library_id=library_id,
    )
    return JSONResponse(data)


@router.get("/unwatched-table")
@router.get("/unwatched-series-table")
async def unwatched_items_table(
    request: Request,
    page: int = 1,
    page_size: int = 48,
    search: str = "",
    sort: str = "name_asc",
    library_id: str = "",
    scope: PlayScope = Depends(get_scope),
):
    data = await fetch_unwatched_items(
        request,
        scope,
        page=page,
        page_size=page_size,
        search=search,
        sort=sort,
        library_id=library_id,
    )

    filter_params = ""
    if data["search"]:
        filter_params += f"&search={quote(data['search'])}"
    if data["sort"] != "name_asc":
        filter_params += f"&sort={quote(data['sort'])}"
    if data["library_id"]:
        filter_params += f"&library_id={quote(data['library_id'])}"
    if data["page_size"] != 48:
        filter_params += f"&page_size={data['page_size']}"

    return templates.TemplateResponse(
        request,
        "partials/unwatched_table.html",
        {
            "items": data["items"],
            "total": data["total"],
            "shown": data["shown"],
            "page": data["page"],
            "total_pages": data["total_pages"],
            "search": data["search"],
            "catalog_available": data["available"],
            "load_error": data["error"],
            "filter_params": filter_params,
            "scope_label": data["scope_label"],
            "empty_label": data["empty_label"],
        },
    )


@router.get("/charts/plays-by-date-stacked")
@cached_response
async def chart_plays_by_date_stacked(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_date_stacked(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-dow")
@cached_response
async def chart_plays_by_dow(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_day_of_week(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-hour")
@cached_response
async def chart_plays_by_hour(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_hour(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-per-month")
@cached_response
async def chart_plays_per_month(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    rows = await stats_db.get_plays_per_month(get_db(), scope, period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-stream-type")
@cached_response
async def chart_plays_by_stream_type(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_stream_type(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/source-resolution")
@cached_response
async def chart_source_resolution(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_source_resolution_distribution(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/transcode-ratio")
@cached_response
async def chart_transcode_ratio(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_transcode_ratio(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/transcode-reasons")
@cached_response
async def chart_transcode_reasons(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    data = await stats_db.get_transcode_reasons_by_client(db, scope, period=period)
    # The page has a colour for "Unknown" and "Other", so these stay as they are
    return JSONResponse({**data, "labels": [t(reason) for reason in data["reasons"]],
                         "from": period.first_day.isoformat(), "to": period.last_day.isoformat()})


@router.get("/charts/top-platforms-stream-type")
@cached_response
async def chart_top_platforms_stream_type(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_top_platforms_with_stream_type(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/top-users-stream-type", dependencies=[Depends(admin_only)])
@cached_response
async def chart_top_users_stream_type(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_top_users_with_stream_type(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/top-users", dependencies=[Depends(admin_only)])
@cached_response
async def chart_top_users(
    scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period), metric: str = "plays"
):
    metric = _validate_metric(metric)
    db = get_db()
    rows = await stats_db.get_top_users(db, scope, limit=10, period=period, metric=metric)
    return JSONResponse(rows)


@router.post("/update-check", dependencies=[Depends(admin_only)])
async def update_check(request: Request):
    update_checker = getattr(request.app.state, "update_checker", None)
    if update_checker:
        try:
            await update_checker.check_once()
        except Exception:
            logger.warning(
                "Manual update check failed: %s", update_checker.info.last_error, exc_info=True
            )
    return _render_update_status(request)


@router.get("/charts/completion-rate")
@cached_response
async def chart_completion_rate(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_completion_breakdown(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/period-comparison")
@cached_response
async def chart_period_comparison(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    result = await stats_db.get_period_comparison(db, scope, period=period)
    return JSONResponse(result)


@router.get("/charts/bandwidth")
@cached_response
async def chart_bandwidth(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_bandwidth_stats(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/plays-by-location")
@cached_response
async def chart_plays_by_location(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_plays_by_location(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/watch-heatmap")
@cached_response
async def chart_watch_heatmap(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_watch_heatmap(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/charts/concurrent-streams")
@cached_response
async def chart_concurrent_streams(scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)):
    db = get_db()
    rows = await stats_db.get_concurrent_streams(db, scope, period=period)
    return JSONResponse(rows)


@router.get("/backup", dependencies=[Depends(admin_only)])
async def backup_database():
    import os
    from pathlib import Path
    import tempfile

    from starlette.background import BackgroundTask
    from starlette.responses import FileResponse

    from empulse.backups import export_snapshot, run_io

    db_path = Path(settings.db_path)
    if str(db_path) == ":memory:" or not db_path.exists():
        return Response(content=t("Database not available for backup"), status_code=400)

    # Reading the raw file would miss commits still in the WAL.
    descriptor, name = tempfile.mkstemp(suffix=".db")
    os.close(descriptor)
    snapshot = Path(name)
    try:
        await run_io(export_snapshot, db_path, snapshot)
    except BaseException:
        snapshot.unlink(missing_ok=True)
        raise
    return FileResponse(
        snapshot,
        media_type="application/octet-stream",
        filename="empulse_backup.db",
        background=BackgroundTask(snapshot.unlink, missing_ok=True),
    )


RESTORE_MAX_BYTES = 500 * 1024 * 1024
# Two uploads at once would race while replacing the staged restore.
_restore_lock = asyncio.Lock()


@router.post("/restore", dependencies=[Depends(admin_only)])
async def restore_database(request: Request):
    import os
    from pathlib import Path
    import sqlite3
    import tempfile

    from empulse.backups import RESTORE_REQUIRED_TABLES, run_io, stage_restore
    from empulse.database import check_migrates

    db_path = Path(settings.db_path)
    if str(db_path) == ":memory:":
        return JSONResponse(
            {"error": t("Cannot restore to in-memory database")}, status_code=400
        )

    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type:
        return JSONResponse({"error": t("Upload a .db file")}, status_code=400)

    form = await request.form()
    upload = form.get("file")
    if not upload or isinstance(upload, str):
        return JSONResponse({"error": t("No file uploaded")}, status_code=400)

    descriptor, name = tempfile.mkstemp(suffix=".db")
    tmp_path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as tmp:
            size = 0
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > RESTORE_MAX_BYTES:
                    return JSONResponse(
                        {"error": t("File too large (max 500MB)")}, status_code=400
                    )
                tmp.write(chunk)
        with tmp_path.open("rb") as tmp:
            if not tmp.read(16).startswith(b"SQLite format 3"):
                return JSONResponse(
                    {"error": t("Invalid SQLite database file")}, status_code=400
                )
        if _restore_lock.locked():
            return JSONResponse(
                {"error": t("Another restore is in progress")}, status_code=409
            )
        async with _restore_lock:
            try:
                await check_migrates(tmp_path)
            except sqlite3.Error:
                return JSONResponse(
                    {"error": t("Uploaded database is not compatible with this Empulse version")},
                    status_code=400,
                )
            try:
                await run_io(stage_restore, tmp_path, db_path)
            except ValueError:
                # Fixed text: exception messages may carry internal details.
                required = ", ".join(sorted(RESTORE_REQUIRED_TABLES))
                return JSONResponse(
                    {"error": t("Invalid database: it must contain the %(tables)s tables", tables=required)},
                    status_code=400,
                )
            except (sqlite3.Error, RuntimeError):
                return JSONResponse(
                    {"error": t("Uploaded file is not a valid database")}, status_code=400
                )
    finally:
        tmp_path.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(f"{tmp_path}{suffix}").unlink(missing_ok=True)

    return JSONResponse(
        {
            "status": "scheduled",
            "message": t(
                "Restore scheduled. Restart Empulse to apply it; the current "
                "database is kept as a rescue copy and all sessions are signed out."
            ),
        }
    )


@router.get("/random-posters")
async def random_posters(request: Request, limit: int = 24):
    """Return cached item IDs for the login poster wall (unauthenticated).

    Only cached posters are listed, because /api/login-posters serves nothing else.
    """
    limit = max(1, min(limit, 48))
    poster_cache = getattr(request.app.state, "poster_cache", None)
    ids = poster_cache.item_ids if poster_cache else []
    return JSONResponse(ids[:limit], headers={"Cache-Control": "public, max-age=300"})


@router.get("/login-posters/{item_id}")
async def login_poster(request: Request, item_id: str):
    """Serve login poster wall images from the cache only (unauthenticated).

    Everything else under /api/img requires a session, so anonymous visitors
    cannot enumerate library artwork by item ID.
    """
    poster_cache = getattr(request.app.state, "poster_cache", None)
    cached = poster_cache.get_image(item_id) if poster_cache else None
    if not cached:
        return Response(status_code=404)
    content, content_type = cached
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/display-settings")
async def get_display_settings_api(request: Request):
    return JSONResponse(display_defaults(request))


@router.post("/display-settings")
async def save_display_settings_api(request: Request):
    user = getattr(request.state, "user", None)
    if not user or user.role != "admin":
        return JSONResponse({"error": t("Admin access required")}, status_code=403)

    data = await request.json()
    db = get_db()
    saved = await save_display_settings(db, data)
    request.app.state.display_settings = saved
    return JSONResponse(saved)


class DisplayChoice(BaseModel):
    """An empty value takes the choice back."""
    language: str
    date_format: str
    time_format: str
    week_start: str


@router.get("/display-choice")
async def display_choice_dialog(request: Request):
    return templates.TemplateResponse(request, "partials/display_choice_dialog.html", {"choice": choice_dialog(request)})


@router.put("/display-choice")
async def save_display_choice(request: Request, choice: DisplayChoice):
    """Always of whoever is signed in, so that nobody can change that of someone else."""
    values = choice.model_dump()
    if any(value and value not in CHOICES[name] for name, value in values.items()):
        return Response(status_code=400)
    response = JSONResponse({"status": "ok"})
    if request.state.user.user_id == LOCAL_ADMIN:
        keep_choice_in_browser(response, values)
    else:
        await save_own_choice(get_db(), request.state.user.user_id, values)
    keep_language_for_login(response, values["language"])
    return response


@router.get("/timezones")
async def list_timezones():
    from empulse.formatting import COMMON_TIMEZONES

    return JSONResponse(COMMON_TIMEZONES)


@router.post("/servers/{position}/test", dependencies=[Depends(admin_only)])
async def test_connection(request: Request, position: int):
    """The servers of the settings, after asking the one at this position in the config."""
    connections = connections_of(request)
    if not connections or not 0 <= position < len(connections.clients):
        return Response(status_code=404)
    await connections.test(position)
    return templates.TemplateResponse(
        request, "partials/servers.html", {"servers": await connections.status(), "tested": position}
    )


@router.put("/chosen-server")
async def choose_server(request: Request, server: int | None = None, scope: PlayScope = Depends(get_full_scope)):
    """Remember the choice of the navigation, or forget it. A number that does not exist means all servers.

    Only this sets the cookie: Safari keeps one from a script for a week only, and a page that is
    under way while someone chooses would bring the earlier choice back. Scripts read it, see app.js."""
    if not scope.is_everyone and not await choosable_servers(request, scope):
        return Response(status_code=403)
    response = JSONResponse({"status": "ok"})
    if server is None:
        response.delete_cookie(SERVER_COOKIE, samesite="lax")
    else:
        response.set_cookie(SERVER_COOKIE, str(server), max_age=365 * 24 * 3600, samesite="lax")
    return response


@router.delete("/users/{user_id}", dependencies=[Depends(admin_only)])
async def delete_removed_user(request: Request, user_id: str):
    removed_users = getattr(request.app.state, "removed_users", None)
    if removed_users is None:  # in-memory database
        return Response(status_code=503)
    try:
        await removed_users.delete(user_id)
    except ChangeError as error:
        return JSONResponse({"error": t(message_of(error))}, status_code=409)
    return JSONResponse({"status": "deleted"})


@router.put("/users/{user_id}/enabled", dependencies=[Depends(admin_only)])
async def set_user_enabled(request: Request, user_id: str):
    if not is_valid_id(user_id):
        return Response(status_code=400)
    data = await request.json()
    enabled = bool(data.get("enabled", False))
    db = get_db()
    user = await users_db.get_user(db, user_id)
    if not user:
        return Response(status_code=404)
    await users_db.set_user_enabled(db, user_id, enabled)
    # If disabling, revoke all active login sessions for this user
    if not enabled:
        await users_db.revoke_sessions(db, [user_id])
        await db.commit()
    return JSONResponse({"status": "updated", "enabled": enabled})
