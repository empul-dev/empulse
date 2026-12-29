"""Year in review: the pages, their data and the titles an admin keeps out of it."""

import logging
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiosqlite
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import Response

from empulse.app import templates
from empulse.database import get_db
from empulse.db import libraries as libraries_db, persons as persons_db, review as review_db, servers as servers_db, users as users_db
from empulse.i18n import t
from empulse.play_scope import PlayScope
from empulse.web.servers import clients_for, has_several_servers
from empulse.web.deps import admin_only, get_full_scope, get_scope, require_self_or_admin
from empulse.web.display import display_tz

logger = logging.getLogger("empulse.review")

router = APIRouter()


def _default_review_year(years: list[int], now: datetime) -> int | None:
    """The newest year, but not a running one before November if there is an older one."""
    if len(years) > 1 and years[0] == now.year and now.month < 11:
        return years[1]
    return years[0] if years else None


def _pick_year(years: list[int], wanted: int | None, tz: str) -> int | None:
    return wanted if wanted in years else _default_review_year(years, datetime.now(ZoneInfo(tz)))


def _banner_year(tz: str) -> int | None:
    """The year the dashboard points to, in December and January only."""
    now = datetime.now(ZoneInfo(tz))
    return {12: now.year, 1: now.year - 1}.get(now.month)


def _banner_user(request: Request) -> str | None:
    """Admins see everyone's year on the dashboard, viewers their own."""
    user = request.state.user
    return None if user.role == "admin" else user.user_id


async def review_banner(request: Request, db: aiosqlite.Connection) -> dict | None:
    """Year and link for the dashboard, if there is something to review."""
    tz = display_tz(request)
    year, user_id = _banner_year(tz), _banner_user(request)
    if year is None or not await review_db.has_review(db, year, user_id, tz):
        return None
    path = "/reviews" if user_id is None else f"/users/{quote(user_id, safe='')}/review"
    return {"year": year, "url": f"{path}?year={year}"}


@router.get("/api/review-banner/posters")
async def banner_posters(request: Request, scope: PlayScope = Depends(get_scope)) -> list[str]:
    """Loaded by the banner itself, so a closed one costs nothing."""
    tz = display_tz(request)
    year = _banner_year(tz)
    return await review_db.get_top_posters(get_db(), scope, year, tz) if year is not None else []


async def _movie_ratings(request: Request, scope: PlayScope, movies: list[dict]) -> dict[str, float]:
    """Community ratings from Emby. The review also works without them."""
    if not movies:
        return {}
    ids = [movie["poster_id"] for movie in movies]
    ratings = {}
    for client in clients_for(request, scope):
        try:
            ratings.update(await client.get_movie_ratings(ids))
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("Year in review without movie ratings from one server: %s", type(e).__name__)
    return ratings


async def _server_names(request: Request, db: aiosqlite.Connection, user_id: str) -> str | None:
    """The names of the servers the person is on."""
    if has_several_servers(request):
        numbers = set((await servers_db.get_numbers_of_users(db, await persons_db.get_user_ids(db, user_id))).values())
        return " & ".join(s["name"] for s in await servers_db.get_all(db) if s["id"] in numbers and s["name"]) or None
    server = await libraries_db.get_server_info(db)
    return server["server_name"] if server else None


@router.get("/reviews", dependencies=[Depends(admin_only)])
async def reviews_page(request: Request, year: int | None = None):
    """Create the videos of several users in a row."""
    db = get_db()
    tz = display_tz(request)
    years = await review_db.get_review_years(db, tz=tz)
    year = _pick_year(years, year, tz)
    users = await review_db.get_review_users(db, year, tz) if year is not None else []
    return templates.TemplateResponse(request, "reviews.html", {
        "active": "users", "years": years, "year": year, "users": users,
    })


@router.get("/users/{user_id}/review")
async def review_page(
    request: Request, user_id: str, year: int | None = None, scope: PlayScope = Depends(get_full_scope)
):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    tz = display_tz(request)
    years = await review_db.get_review_years(get_db(), user_id, tz)
    return templates.TemplateResponse(request, "review.html", {
        "active": "users", "user_id": user_id, "years": years, "year": _pick_year(years, year, tz),
    })


@router.get("/api/users/{user_id}/review")
async def review_data(request: Request, user_id: str, year: int, scope: PlayScope = Depends(get_full_scope)):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    db = get_db()
    tz = display_tz(request)
    if year not in await review_db.get_review_years(db, user_id, tz):
        raise HTTPException(status_code=404)
    user = await users_db.get_person(db, user_id)
    review = await review_db.get_year_review(db, scope, user_id, year, tz)
    movies = review.pop("movies")
    if request.state.user.role != "admin":
        del review["hidden"]
    return review | {
        **review_db.movie_highlights(movies, await _movie_ratings(request, scope, movies)),
        "username": (user or {}).get("username") or t("Unknown"),
        "server_name": await _server_names(request, db, user_id),
    }


@router.put("/api/users/{user_id}/review/hidden/{play_id}", dependencies=[Depends(admin_only)])
async def hide_title(user_id: str, play_id: int):
    if not await review_db.hide_title(get_db(), user_id, play_id):
        raise HTTPException(status_code=404)
    return Response(status_code=204)


@router.delete("/api/users/{user_id}/review/hidden/{play_id}", dependencies=[Depends(admin_only)])
async def show_title(user_id: str, play_id: int):
    if not await review_db.show_title(get_db(), user_id, play_id):
        raise HTTPException(status_code=404)
    return Response(status_code=204)
