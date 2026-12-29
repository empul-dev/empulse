"""Which language and formats a request gets.

Each comes from the own display choice of whoever is signed in. Without one, the language is that of the browser, and a
format is the display default, which is either fixed or automatic: what fits the language and region.
"""

from collections.abc import Mapping
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from babel import Locale, UnknownLocaleError
from babel.core import get_global
from starlette.requests import Request
from starlette.responses import Response

from empulse.db.display import CHOICES, NOTHING_SAVED, checked_choice
from empulse.formatting import DEFAULT_DISPLAY, FORMATS
from empulse.i18n import DEFAULT_LANGUAGE, LANGUAGES, language, set_language

LANGUAGE_COOKIE = "empulse_language"  # chosen by whoever signed in last in this browser, for the login page
LOCAL_CHOICE_COOKIE = "empulse_local_choice"  # of the local admin, who is no user in the database
COOKIE_SECONDS = 365 * 24 * 3600


def _wanted_languages(request: Request) -> tuple[tuple[str, str], ...]:
    return _parse_languages(request.headers.get("accept-language", ""))


@lru_cache
def _parse_languages(header: str) -> tuple[tuple[str, str], ...]:
    """Those of the browser with their region or "", the best first: ``de-AT,de;q=0.9,en;q=0.8``."""
    wanted = []
    for part in header.replace(" ", "").split(","):
        tag, _, weight = part.partition(";q=")
        try:
            weight = float(weight or 1)
        except ValueError:
            continue
        name, *others = tag.split("-")
        region = next((other for other in others if len(other) == 2 or len(other) == 3 and other.isdecimal()), "")
        if name and weight > 0:
            wanted.append((weight, name.lower(), region.upper()))
    wanted.sort(key=lambda entry: -entry[0])  # equal ones keep their order
    return tuple((name, region) for _, name, region in wanted)


def _browser_language(request: Request) -> str:
    return next((name for name, _ in _wanted_languages(request) if name in LANGUAGES), DEFAULT_LANGUAGE)


@lru_cache
def _fitting_formats(name: str, region: str) -> dict:
    """What people in this region are used to, or without one, where most of them speak the language."""
    try:
        locale = Locale(name, territory=region) if region else None
    except UnknownLocaleError:
        locale = None
    if locale is None:
        if name == "en":  # 03/04 would be ambiguous
            return {format_name: DEFAULT_DISPLAY[format_name] for format_name in FORMATS}
        locale = Locale.parse(get_global("likely_subtags")[name])
    date = locale.date_formats["short"].format  # such as "%(dd)s/%(MM)s/%(y)s"
    first = min("yMd", key=date.index)
    day_first = "DD.MM.YYYY" if "." in date else "DD/MM/YYYY"
    return {
        "date_format": {"y": "YYYY-MM-DD", "M": "MM/DD/YYYY", "d": day_first}[first],
        "time_format": "12h" if "%(a)s" in locale.time_formats["short"].format else "24h",
        "week_start": "sunday" if locale.first_week_day == 6 else "monday",
    }


def display_defaults(request: Request) -> dict:
    """What an admin has set for everyone, also where it is automatic."""
    return {**NOTHING_SAVED, **(getattr(request.app.state, "display_settings", None) or {})}


def display_tz(request: Request) -> str:
    """The display timezone, or UTC if it is unknown."""
    tz = display_defaults(request)["timezone"] or "UTC"
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz


def _formats(request: Request, name: str, choice: Mapping) -> dict:
    """For someone who reads this language."""
    # The first one is that of the browser itself. Many also send en-US, whatever their region
    browser_language, region = next(iter(_wanted_languages(request)), ("", ""))
    fitting = _fitting_formats(name, region if browser_language == name else "")
    defaults = display_defaults(request)
    return {
        key: choice.get(key) or (defaults[key] if defaults[key] in values else fitting[key])
        for key, values in FORMATS.items()
    }


def display_of(request: Request) -> dict:
    """The settings that formatting.py and the scripts take, for whoever sends the request."""
    return {**_formats(request, language(), _own_choice(request)), "timezone": display_tz(request)}


def _own_choice(request: Request) -> dict:
    return getattr(request.state, "own_choice", {})


def choice_in_browser(request: Request) -> dict:
    values = request.cookies.get(LOCAL_CHOICE_COOKIE, "").split("|")
    return checked_choice(dict(zip(CHOICES, values)))


def apply_choice(request: Request, stored: Mapping | None) -> None:
    """Once the login check knows who sends the request. None for the local admin, whose choice is in the browser."""
    choice = choice_in_browser(request) if stored is None else checked_choice(stored)
    request.state.own_choice = choice
    set_language(choice["language"] or _browser_language(request))


def keep_choice_in_browser(response: Response, choice: Mapping) -> None:
    value = "|".join(choice[name] or "" for name in CHOICES)
    response.set_cookie(LOCAL_CHOICE_COOKIE, value, max_age=COOKIE_SECONDS, samesite="lax", httponly=True)


def keep_language_for_login(response: Response, chosen: str | None) -> None:
    """None if someone reads the language of the browser, so that the login page does not stay in that of the last one."""
    if chosen:
        response.set_cookie(LANGUAGE_COOKIE, chosen, max_age=COOKIE_SECONDS, samesite="lax", httponly=True)
    else:
        response.delete_cookie(LANGUAGE_COOKIE, samesite="lax", httponly=True)


def choice_dialog(request: Request) -> dict:
    """What the dialog shows: the own choice, and for each language which formats someone gets without one."""
    return {
        "chosen": _own_choice(request),
        "browser_language": _browser_language(request),
        "defaults": {name: _formats(request, name, {}) for name in LANGUAGES},
    }


class LanguageMiddleware:
    """For the pages before signing in. Afterwards apply_choice sets the language again."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            last_used = request.cookies.get(LANGUAGE_COOKIE)
            set_language(last_used if last_used in LANGUAGES else _browser_language(request))
        await self.app(scope, receive, send)
