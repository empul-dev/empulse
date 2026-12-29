import asyncio
import hashlib
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import FileSystemLoader, Template, select_autoescape
from pathlib import Path
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response

from empulse.config import settings
from empulse.database import init_db, get_db, close_db
from empulse.backups import database_lock, run_io
from empulse.restore import apply_pending_restore
from empulse.version import get_version
from empulse.web.servers import SERVER_COOKIE, shown_server_names
from empulse.web.display import LanguageMiddleware, display_of
from empulse.play_scope import EVERYONE
from empulse import i18n
from empulse.stream_kind import STREAM_KINDS
from empulse.translated_templates import TranslatedEnvironment
from empulse.formatting import (
    FORMAT_EXAMPLES,
    FORMATS,
    format_date,
    format_day,
    format_time,
    format_datetime,
    format_duration,
    format_date_short,
    format_last_seen,
    format_month,
    format_hours,
    format_size,
    format_transcode_reason,
    derive_transcode_summary,
)

logger = logging.getLogger("empulse")

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
VERSION = get_version()


def asset_url(path: str) -> str:
    """URL of a static file that changes with the file, so that browsers can keep it."""
    try:
        changed = (STATIC_DIR / path).stat().st_mtime_ns
    except OSError:
        changed = 0  # a missing file must not break the page
    # The release too, because a package can have the same modification time in every build
    return f"/static/{path}?v={VERSION}-{changed}"


def texts_url() -> str | None:
    """The texts of the static scripts in the language of the request, if they need any. Like asset_url, it changes with them."""
    name = i18n.language()
    if name == i18n.DEFAULT_LANGUAGE:
        return None
    return f"/static/texts-{name}.js?v={hashlib.sha256(i18n.script_texts(name).encode()).hexdigest()[:12]}"


class EmpulseTemplates(Jinja2Templates):
    """Auto-inject current_user, CSP nonce, and display settings into all template contexts."""

    def TemplateResponse(self, request: Request, name: str, context: dict | None = None, **kwargs):
        context = dict(context or {})
        context.setdefault("request", request)
        if request:
            context["server_names"] = shown_server_names(request)
            context["server_suffix"] = {number: f" · {name}" for number, name in context["server_names"].items()}
            # Plays of a linked user stay when their server is closed. Its titles would open a 403.
            context["may_see"] = getattr(request.state, "scope", EVERYONE).may_see
            # Set by get_scope, so only pages that follow the choice offer it
            context["choosable_servers"] = getattr(request.state, "choosable_servers", {})
            context["chosen_server"] = getattr(request.state, "chosen_server", None)
            if not context.get("current_user"):
                context["current_user"] = getattr(request.state, "user", None)
            if not context.get("csp_nonce"):
                context["csp_nonce"] = getattr(request.state, "csp_nonce", "")
            if "update_available" not in context:
                checker = getattr(request.app.state, "update_checker", None)
                context["update_available"] = bool(
                    checker and checker.info.update_available
                )
            context["display"] = display_of(request)
        return super().TemplateResponse(request, name, context, **kwargs)

    def get_template(self, name: str) -> Template:
        return self.env.for_language(i18n.language()).get_template(name)


templates = EmpulseTemplates(env=TranslatedEnvironment(
    loader=FileSystemLoader(BASE_DIR / "templates"), autoescape=select_autoescape(),
))


templates.env.add_extension("jinja2.ext.i18n")
templates.env.install_gettext_callables(i18n.t, i18n.ngettext, newstyle=True, pgettext=i18n.pgettext)
# For values: _() is only for texts in the template, because it trusts them as HTML
templates.env.filters["translate"] = i18n.t
templates.env.filters["number"] = i18n.number
templates.env.filters["exact_number"] = i18n.exact_number
templates.env.globals["language"] = i18n.language
templates.env.globals["languages"] = i18n.LANGUAGES
templates.env.globals["formats"] = FORMATS
templates.env.globals["format_examples"] = FORMAT_EXAMPLES
templates.env.globals["texts_url"] = texts_url
templates.env.globals["version"] = VERSION
templates.env.globals["asset_url"] = asset_url
templates.env.globals["server_cookie"] = SERVER_COOKIE
templates.env.globals["stream_kinds"] = STREAM_KINDS

templates.env.filters["fmt_date"] = format_date
templates.env.filters["fmt_day"] = format_day
templates.env.filters["fmt_time"] = format_time
templates.env.filters["fmt_datetime"] = format_datetime
templates.env.filters["fmt_month"] = format_month
templates.env.filters["fmt_size"] = format_size
templates.env.filters["fmt_hours"] = format_hours
templates.env.filters["fmt_duration"] = format_duration
templates.env.filters["fmt_date_short"] = format_date_short
templates.env.filters["fmt_last_seen"] = format_last_seen
templates.env.filters["fmt_transcode_reason"] = format_transcode_reason
templates.env.filters["transcode_summary"] = derive_transcode_summary


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.db_path != ":memory:":
        rescue = await run_io(apply_pending_restore, Path(settings.db_path))
        if rescue:
            logger.info("Applied uploaded restore; previous files kept in %s", rescue)
    with database_lock(Path(settings.db_path)):
        try:
            async with _lifespan(app):
                yield
        finally:
            await close_db()


@asynccontextmanager
async def _lifespan(app: FastAPI):
    from empulse.emby.client import validate_emby_url

    server = app.state.emby_server
    servers = settings.servers
    for configured in servers:
        validate_emby_url(configured)
    multiple = len(servers) > 1

    await init_db()
    logger.info("Database initialized")

    db = get_db()

    # Load display settings into app state
    from empulse.db.display import get_display_settings

    app.state.display_settings = await get_display_settings(db)
    logger.info(f"Display settings: tz={app.state.display_settings['timezone']}")

    # Invalidate all login sessions on startup so restarts force re-login
    await db.execute("DELETE FROM login_sessions")
    await db.commit()
    logger.info("All login sessions cleared on startup")

    from empulse.activity.session_state import AllSessions, SessionStateTracker
    from empulse.connections import Connections
    from empulse.returning_server import ReturningServer

    trackers = [SessionStateTracker() for _ in servers]
    state_tracker = AllSessions(trackers) if multiple else trackers[0]
    if settings.db_path == ":memory:":
        connections = Connections(servers, get_db)
    else:
        returning = ReturningServer(Path(settings.db_path), settings.secret_key, state_tracker)
        connections = Connections(servers, get_db, returning.give_prefix)
    app.state.connections = connections
    clients = connections.clients
    # Also without an API key, because logins need it
    auth_emby_client = app.state.emby_client = clients[0]
    try:
        await connections.start()
    except BaseException:
        await connections.close()
        raise

    if settings.db_path != ":memory:":
        from empulse.linked_users import LinkedUsers
        from empulse.play_time_repair import PlayTimeRepair
        from empulse.playback_import import PlaybackImport
        from empulse.removed_users import RemovedUsers

        app.state.linked_users = LinkedUsers(Path(settings.db_path), settings.secret_key, state_tracker)
        app.state.play_time_repair = PlayTimeRepair(
            Path(settings.db_path), settings.secret_key, state_tracker
        )
        app.state.playback_import = PlaybackImport(
            Path(settings.db_path), settings.secret_key, state_tracker, auth_emby_client
        )
        app.state.removed_users = RemovedUsers(
            Path(settings.db_path), settings.secret_key, state_tracker, auth_emby_client,
            client_of=connections.client_of if multiple else None,
        )

    if not settings.auth_password and not server.api_key:
        logger.warning(
            "No AUTH_PASSWORD or EMBY_API_KEY set — the application is accessible without authentication! "
            "Set AUTH_PASSWORD in your .env file or configure EMBY_API_KEY to enable authentication."
        )

    tasks = []
    try:
        if not settings.disable_update_check:
            from empulse.update_checker import UpdateChecker

            update_checker = UpdateChecker(get_version(), settings.update_check_interval)
            app.state.update_checker = update_checker
            tasks.append(asyncio.create_task(update_checker.run()))
            logger.info("Update checker started")

        if server.api_key:
            from empulse.activity.poller import SessionPoller
            from empulse.activity.processor import ActivityProcessor
            from empulse.web.websocket import manager as ws_manager

            from empulse.emby.websocket import EmbyWebSocket
            from empulse.movie_identity import MovieIdentitySync
            from empulse.series_identity import SeriesIdentitySync
            from empulse.web.poster_cache import PosterWallCache

            app.state.ws_manager = ws_manager
            app.state.state_tracker = state_tracker
            for config, client, tracker in zip(servers, clients, trackers):
                processor = ActivityProcessor(tracker, get_db)
                poller = SessionPoller(
                    client, processor, ws_manager, first=client is auth_emby_client,
                    after_user_sync=connections.mark_users_on_no_server if multiple else None,
                )
                emby_ws = EmbyWebSocket(poller, config)
                tasks.append(asyncio.create_task(poller.run()))
                tasks.append(asyncio.create_task(emby_ws.run()))
                if client is auth_emby_client:
                    app.state.poller = poller
                    app.state.emby_ws = emby_ws

            tasks.append(asyncio.create_task(MovieIdentitySync(clients, get_db).run()))
            tasks.append(asyncio.create_task(SeriesIdentitySync(clients, get_db).run()))
            poster_cache = PosterWallCache(auth_emby_client)
            tasks.append(asyncio.create_task(poster_cache.run()))
            app.state.poster_cache = poster_cache
            logger.info("Poster wall cache started")
        else:
            logger.warning("No EMBY_API_KEY configured - polling disabled")

        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await connections.close()
        logger.info("Shutdown complete")


class SecurityHeadersMiddleware:
    """Security headers, the CSP nonce of the request, and browser caching of assets."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # Generate per-request nonce for CSP script-src
        nonce = secrets.token_urlsafe(16)
        scope.setdefault("state", {})["csp_nonce"] = nonce
        # The URLs in the templates change with the files, see asset_url
        versioned = scope["path"].startswith("/static/") and scope["query_string"].startswith(b"v=")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; "
                    f"script-src 'self' 'nonce-{nonce}' https://unpkg.com https://cdn.jsdelivr.net; "
                    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
                    "font-src 'self' https://fonts.gstatic.com; "
                    "img-src 'self' data:; "
                    "connect-src 'self' ws: wss: https://cdn.jsdelivr.net; "
                    "frame-ancestors 'none'"
                )
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
                if scope["scheme"] == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                if versioned and message["status"] in (200, 304):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
            await send(message)

        await self.app(scope, receive, send_with_headers)


class CompressionMiddleware(GZipMiddleware):
    """Compresses everything but downloads, which would only take longer in a local network.

    Images and fonts, which are compressed already, are left alone by GZipMiddleware.
    """

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api/backup", "/api/export/")):
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


def create_app() -> FastAPI:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    app = FastAPI(title="Empulse", lifespan=lifespan)

    from empulse.emby.server import EmbyServer
    from empulse.web.media_cache import MediaCache

    app.state.emby_server = EmbyServer(settings.emby_url, settings.emby_api_key)
    app.state.media_cache = MediaCache.beside_database(settings.db_path, app.state.emby_server)
    for name in i18n.LANGUAGES.keys() - {i18n.DEFAULT_LANGUAGE}:
        texts = Response(i18n.script_texts(name), media_type="text/javascript")
        app.add_route(f"/static/texts-{name}.js", lambda _, texts=texts: texts)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from empulse.web.router import router as web_router
    from empulse.web.api import router as api_router
    from empulse.web.linked_users import router as linked_users_router
    from empulse.web.play_time import router as play_time_router
    from empulse.web.playback_import import router as playback_import_router
    from empulse.web.cleanup import router as cleanup_router
    from empulse.web.diary import router as diary_router
    from empulse.web.review import router as review_router
    from empulse.web.transcoding import router as transcoding_router
    from empulse.web.websocket import router as ws_router

    app.include_router(web_router)
    app.include_router(cleanup_router)
    app.include_router(transcoding_router)
    app.include_router(api_router, prefix="/api")
    app.include_router(linked_users_router, prefix="/api")
    app.include_router(play_time_router, prefix="/api")
    app.include_router(playback_import_router, prefix="/api")
    app.include_router(diary_router)
    app.include_router(review_router)
    app.include_router(ws_router)

    @app.exception_handler(404)
    async def not_found_handler(request: Request, exc):
        if request.headers.get("hx-request"):
            return Response(status_code=404)
        return templates.TemplateResponse(request, "404.html", status_code=404)

    @app.exception_handler(500)
    async def server_error_handler(request: Request, exc):
        if request.headers.get("hx-request"):
            return Response(status_code=500)
        return templates.TemplateResponse(request, "500.html", status_code=500)

    # Auth middleware is always active — authentication is mandatory.
    # If no AUTH_PASSWORD or EMBY_API_KEY is configured, the login page
    # will show a setup message prompting the admin to configure auth.
    from empulse.web.auth import AuthMiddleware

    app.add_middleware(
        AuthMiddleware,
        secret=settings.secret_key,
    )

    app.add_middleware(LanguageMiddleware)  # before the login, whose pages have texts too
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CompressionMiddleware, minimum_size=1000, compresslevel=3)  # for a page, 5 takes twice as long for 7 % less
    return app
