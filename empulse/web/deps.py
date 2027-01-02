import re
from dataclasses import replace
from datetime import date

from fastapi import Depends, HTTPException, Request
from starlette.responses import Response

from empulse import database
from empulse.database import get_db
from empulse.db import persons as persons_db
from empulse.db.history import ChartPart
from empulse.period import Period
from empulse.play_scope import EVERYONE, PlayScope
from empulse.web.auth import SessionUser
from empulse.web.display import display_tz
from empulse.web.servers import SERVER_COOKIE, choosable_servers


_VALID_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def is_valid_id(value: str) -> bool:
    """Whether it can be an ID of Emby, with or without the prefix of its server."""
    return _VALID_ID.fullmatch(value) is not None


def get_database():
    return get_db()


def get_period(request: Request, days: int = 30) -> Period:
    """Route dependency: the Period for ``?days=`` in the display timezone."""
    return Period.last(days, display_tz(request))


def get_chart_part(request: Request) -> ChartPart:
    """Route dependency: the part of a chart whose plays the history shows, from the link behind it."""
    asked = request.query_params
    try:
        first, last = date.fromisoformat(asked.get("from", "")), date.fromisoformat(asked.get("to", ""))
        if last < first:
            raise ValueError
        period = Period((last - first).days + 1, display_tz(request), last)
        period.bounds  # fails outside the calendar
    except (ValueError, OverflowError):
        period = None
    return ChartPart(period, asked.get("client"), tuple(asked.getlist("reason")[:50]), bool(asked.get("counted")))


def forbidden_response(request: Request) -> Response:
    """Shared 403 response: bare status for htmx requests, rendered page otherwise.

    Mirrors AuthMiddleware._forbidden so both the middleware's admin-route gate
    and per-endpoint self-or-admin checks behave identically.
    """
    if request.headers.get("hx-request"):
        return Response(status_code=403)
    from empulse.app import templates

    return templates.TemplateResponse(request, "403.html", status_code=403)


def require_self_or_admin(request: Request, scope: PlayScope, user_id: str) -> Response | None:
    """Return a 403 response unless the current session user is an admin or
    is viewing their own data, also that of a user they are linked to, else None."""
    return None if scope.is_own(user_id) else forbidden_response(request)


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


async def get_session_scope(user: SessionUser) -> PlayScope:
    """Asked for with every request and message, because an admin can link or unlink them any time."""
    return EVERYONE if user.role == "admin" else await persons_db.get_person_scope(database.get_db(), user.user_id)


async def get_full_scope(request: Request) -> PlayScope:
    """Route dependency for pages that show everything whatever server was chosen, such as those of
    a single title, and for images: admins read everyone's plays, everyone else only their own."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=403)
    request.state.scope = await get_session_scope(user)  # also for the links, see EmpulseTemplates
    return request.state.scope


async def get_scope(request: Request, scope: PlayScope = Depends(get_full_scope)) -> PlayScope:
    """Route dependency: the same, but only on the server chosen in the navigation. A page that
    takes it also shows the selector, see EmpulseTemplates."""
    servers = await choosable_servers(request, scope)
    wanted = request.cookies.get(SERVER_COOKIE)
    chosen = next((number for number in servers if str(number) == wanted), None)
    request.state.choosable_servers, request.state.chosen_server = servers, chosen
    return replace(scope, server=chosen)


async def get_filtered_scope(user_id: str = "", scope: PlayScope = Depends(get_scope)) -> PlayScope:
    """Route dependency: the same, but only the person an admin chose with ``?user_id=``."""
    return scope.narrowed_to(await persons_db.get_person_scope(database.get_db(), user_id)) if user_id else scope
