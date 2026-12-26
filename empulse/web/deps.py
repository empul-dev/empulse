from dataclasses import replace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException, Request
from starlette.responses import Response

from empulse.database import get_db
from empulse.formatting import DEFAULT_DISPLAY
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web.auth import SessionUser
from empulse.web.servers import choosable_servers

SERVER_COOKIE = "empulse_server"


def get_database():
    return get_db()


def display_tz(request: Request) -> str:
    """The display timezone, or UTC if it is unset or unknown."""
    display = getattr(request.app.state, "display_settings", None) or DEFAULT_DISPLAY
    tz = display.get("timezone") or "UTC"
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz


def get_period(request: Request, days: int = 30) -> Period:
    """Route dependency: the Period for ``?days=`` in the display timezone."""
    return Period.last(days, display_tz(request))


def forbidden_response(request: Request) -> Response:
    """Shared 403 response: bare status for htmx requests, rendered page otherwise.

    Mirrors AuthMiddleware._forbidden so both the middleware's admin-route gate
    and per-endpoint self-or-admin checks behave identically.
    """
    if request.headers.get("hx-request"):
        return Response(status_code=403)
    from empulse.app import templates

    return templates.TemplateResponse(request, "403.html", status_code=403)


def require_self_or_admin(request: Request, user_id: str) -> Response | None:
    """Return a 403 response unless the current session user is an admin or
    is viewing their own data, else None."""
    user = getattr(request.state, "user", None)
    if not user:
        return forbidden_response(request)
    if user.role == "admin" or user.user_id == user_id:
        return None
    return forbidden_response(request)


async def admin_only(request: Request) -> None:
    """Route dependency: 403 unless the session user is an admin (E-3).

    Defence-in-depth backstop for AuthMiddleware's ADMIN_PREFIXES/-METHODS gate,
    so a newly-added admin route is protected even if the middleware list isn't
    updated. The middleware runs first and renders 403.html for page routes; if
    execution ever reaches here, a bare 403 is fine (these are API/htmx routes).
    """
    user = getattr(request.state, "user", None)
    if not user or user.role != "admin":
        raise HTTPException(status_code=403)


def require_visible(request: Request, scope: PlayScope, owner_id: str) -> Response | None:
    """Return a 403 response unless the ID is from a server they may see, else None. Before any
    cache is asked, and without a word on whether the ID exists."""
    return None if scope.may_see(owner_id) else forbidden_response(request)


def scope_of(user: SessionUser) -> PlayScope:
    return EVERYONE if user.role == "admin" else PlayScope(user.user_id)


async def get_full_scope(request: Request) -> PlayScope:
    """Route dependency for pages that show everything whatever server was chosen, such as those of
    a single title, and for images: admins read everyone's plays, everyone else only their own.

    Async, because FastAPI would run it in a thread otherwise, which takes longer than the check.
    """
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=403)
    return scope_of(user)


async def get_scope(request: Request, scope: PlayScope = Depends(get_full_scope)) -> PlayScope:
    """Route dependency: the same, but only on the server chosen in the navigation. A page that
    takes it also shows the selector, see EmpulseTemplates."""
    servers = choosable_servers(request, scope)
    wanted = request.cookies.get(SERVER_COOKIE)
    chosen = next((number for number in servers if str(number) == wanted), None)
    request.state.choosable_servers, request.state.chosen_server = servers, chosen
    return replace(scope, server=chosen)
