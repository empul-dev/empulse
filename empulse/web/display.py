"""Which language and formats a request gets."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from starlette.requests import Request
from starlette.responses import Response

from empulse.formatting import DEFAULT_DISPLAY
from empulse.i18n import DEFAULT_LANGUAGE, LANGUAGES, set_language

LANGUAGE_COOKIE = "empulse_language"

router = APIRouter()


def preferred_language(accept_language: str) -> str:
    """The first one Empulse has, by the weights of the header: ``de-DE,de;q=0.9,en;q=0.8``."""
    wanted = []
    for part in accept_language.replace(" ", "").lower().split(","):
        tag, _, weight = part.partition(";q=")
        try:
            wanted.append((float(weight or 1), tag.partition("-")[0]))
        except ValueError:
            continue
    wanted.sort(key=lambda entry: -entry[0])  # equal ones keep their order
    return next((name for weight, name in wanted if weight > 0 and name in LANGUAGES), DEFAULT_LANGUAGE)


def _installation(request: Request) -> dict:
    return getattr(request.app.state, "display_settings", None) or DEFAULT_DISPLAY


def display_tz(request: Request) -> str:
    """The display timezone, or UTC if it is unset or unknown."""
    tz = _installation(request).get("timezone") or "UTC"
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz


def display_of(request: Request) -> dict:
    """The settings that formatting.py and the scripts take, for whoever sends the request."""
    return {**DEFAULT_DISPLAY, **_installation(request), "timezone": display_tz(request)}


class LanguageMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            chosen = request.cookies.get(LANGUAGE_COOKIE)
            set_language(chosen if chosen in LANGUAGES else preferred_language(request.headers.get("accept-language", "")))
        await self.app(scope, receive, send)


@router.put("/language")
async def choose_language(language: str) -> Response:
    if language not in LANGUAGES:
        raise HTTPException(status_code=400)
    response = JSONResponse({"status": "ok"})
    response.set_cookie(LANGUAGE_COOKIE, language, max_age=365 * 24 * 3600, samesite="lax", httponly=True)
    return response
