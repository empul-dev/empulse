"""The diary: its page and its data."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from empulse.app import templates
from empulse.database import get_db
from empulse.db import diary as diary_db
from empulse.play_scope import PlayScope
from empulse.web.api import cached_response
from empulse.web.auth import LOCAL_ADMIN
from empulse.web.deps import display_tz, get_full_scope, require_self_or_admin

router = APIRouter()


def _page(request: Request, user_id: str | None):
    return templates.TemplateResponse(request, "diary.html", {"active": "diary", "user_id": user_id})


# Takes the scope for the links of the page, and because a page with get_scope would offer a choice of the server
@router.get("/diary", dependencies=[Depends(get_full_scope)])
async def own_diary_page(request: Request):
    user_id = request.state.user.user_id
    return _page(request, None if user_id == LOCAL_ADMIN else user_id)


@router.get("/users/{user_id}/diary")
async def diary_page(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    return require_self_or_admin(request, scope, user_id) or _page(request, user_id)


@cached_response
async def _remembered_diary(scope: PlayScope, user_id: str, tz: str):
    return JSONResponse(await diary_db.get_diary(get_db(), scope, user_id, tz))


@router.get("/api/users/{user_id}/diary")
async def diary_data(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    tz = display_tz(request)
    tracker = getattr(request.app.state, "state_tracker", None)
    running = {s["history_id"] for s in tracker.get_unsaved_sessions() if s.get("history_id")} if tracker else set()
    if running:  # every poll changes the database then, so there is nothing to remember
        return JSONResponse(await diary_db.get_diary(get_db(), scope, user_id, tz, running))
    return await _remembered_diary(scope, user_id, tz)
