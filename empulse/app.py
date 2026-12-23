import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path
from starlette.requests import Request
from starlette.responses import Response

from empulse.config import settings
from empulse.database import init_db, get_db, close_db
from empulse.backups import database_lock, run_io
from empulse.restore import apply_pending_restore
from empulse.version import get_version
from empulse.formatting import (
    format_date,
    format_time,
    format_datetime,
    format_date_short,
    format_last_seen,
    format_transcode_reason,
    derive_transcode_summary,
)

logger = logging.getLogger("empulse")

BASE_DIR = Path(__file__).parent


class EmpulseTemplates(Jinja2Templates):
    """Auto-inject current_user, CSP nonce, and display settings into all template contexts."""

    def TemplateResponse(self, request: Request, name: str, context: dict | None = None, **kwargs):
        context = dict(context or {})
        context.setdefault("request", request)
        if request:
            if not context.get("current_user"):
                context["current_user"] = getattr(request.state, "user", None)
            if not context.get("csp_nonce"):
                context["csp_nonce"] = getattr(request.state, "csp_nonce", "")
            if "update_available" not in context:
                checker = getattr(request.app.state, "update_checker", None)
                context["update_available"] = bool(
                    checker and checker.info.update_available
                )
            if "display" not in context:
                from empulse.formatting import DEFAULT_DISPLAY

                context["display"] = getattr(
                    request.app.state, "display_settings", DEFAULT_DISPLAY
                )
        return super().TemplateResponse(request, name, context, **kwargs)


templates = EmpulseTemplates(directory=str(BASE_DIR / "templates"))
templates.env.globals["cache_v"] = str(int(time.time()))
templates.env.globals["version"] = get_version()

templates.env.filters["fmt_date"] = format_date
templates.env.filters["fmt_time"] = format_time
templates.env.filters["fmt_datetime"] = format_datetime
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

    validate_emby_url()  # refuse to boot on an unsafe EMBY_URL (A4: S-2, E-4)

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

    # Create EmbyClient for auth even without api_key (needs emby_url)
    from empulse.emby.client import EmbyClient

    auth_emby_client = EmbyClient()
    app.state.emby_client = auth_emby_client

    from empulse.activity.session_state import SessionStateTracker

    state_tracker = SessionStateTracker()
    if settings.db_path != ":memory:":
        from empulse.play_time_repair import PlayTimeRepair

        app.state.play_time_repair = PlayTimeRepair(
            Path(settings.db_path), settings.secret_key, state_tracker
        )

    if not settings.auth_password and not settings.emby_api_key:
        logger.warning(
            "No AUTH_PASSWORD or EMBY_API_KEY set — the application is accessible without authentication! "
            "Set AUTH_PASSWORD in your .env file or configure EMBY_API_KEY to enable authentication."
        )

    poller_task = None
    ws_task = None
    poster_cache_task = None
    movie_identity_task = None
    series_identity_task = None
    update_checker_task = None

    try:
        if not settings.disable_update_check:
            from empulse.update_checker import UpdateChecker

            update_checker = UpdateChecker(get_version(), settings.update_check_interval)
            app.state.update_checker = update_checker
            update_checker_task = asyncio.create_task(update_checker.run())
            logger.info("Update checker started")

        if settings.emby_api_key:
            from empulse.activity.poller import SessionPoller
            from empulse.activity.processor import ActivityProcessor
            from empulse.web.websocket import manager as ws_manager

            emby_client = auth_emby_client  # Reuse the already-created client
            processor = ActivityProcessor(state_tracker, get_db)
            poller = SessionPoller(emby_client, processor, ws_manager)

            app.state.emby_client = emby_client
            app.state.poller = poller
            app.state.ws_manager = ws_manager
            app.state.state_tracker = state_tracker

            poller_task = asyncio.create_task(poller.run())
            logger.info("Session poller started")

            from empulse.movie_identity import MovieIdentitySync
            from empulse.series_identity import SeriesIdentitySync

            movie_identity_task = asyncio.create_task(MovieIdentitySync(emby_client, get_db).run())
            series_identity_task = asyncio.create_task(SeriesIdentitySync(emby_client, get_db).run())

            from empulse.emby.websocket import EmbyWebSocket

            emby_ws = EmbyWebSocket(poller)
            ws_task = asyncio.create_task(emby_ws.run())
            app.state.emby_ws = emby_ws
            logger.info("Emby WebSocket listener started")

            from empulse.web.poster_cache import PosterWallCache

            poster_cache = PosterWallCache(emby_client)
            poster_cache_task = asyncio.create_task(poster_cache.run())
            app.state.poster_cache = poster_cache
            logger.info("Poster wall cache started")
        else:
            logger.warning("No EMBY_API_KEY configured - polling disabled")

        yield
    finally:
        tasks = [
            task for task in (
                poller_task, ws_task, poster_cache_task,
                update_checker_task, movie_identity_task, series_identity_task,
            ) if task is not None
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await auth_emby_client.close()
        if hasattr(app.state, "image_client"):
            await app.state.image_client.aclose()
        logger.info("Shutdown complete")


def create_app() -> FastAPI:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    app = FastAPI(title="Empulse", lifespan=lifespan)

    from empulse.web.media_cache import MediaCache

    app.state.media_cache = MediaCache.beside_database(settings.db_path, settings.emby_url)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    from empulse.web.router import router as web_router
    from empulse.web.api import router as api_router
    from empulse.web.play_time import router as play_time_router
    from empulse.web.review import router as review_router
    from empulse.web.websocket import router as ws_router

    app.include_router(web_router)
    app.include_router(api_router, prefix="/api")
    app.include_router(play_time_router, prefix="/api")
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

    @app.middleware("http")
    async def security_headers(request, call_next):
        # Generate per-request nonce for CSP script-src
        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' https://unpkg.com https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self' ws: wss: https://cdn.jsdelivr.net; "
            "frame-ancestors 'none'"
        )
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=()"
        )
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        return response

    return app
