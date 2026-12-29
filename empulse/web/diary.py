"""The diary: its page and its data."""

import asyncio
import logging
from collections.abc import Container

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from empulse.activity.session_state import history_ids
from empulse.app import templates
from empulse.database import get_db
from empulse.db import diary as diary_db, persons as persons_db, users as users_db
from empulse.emby import cache as emby_cache
from empulse.emby.models import EmbyUsedItem
from empulse.i18n import t
from empulse.play_scope import PlayScope
from empulse.web.api import cached_response
from empulse.web.auth import LOCAL_ADMIN
from empulse.web.deps import get_full_scope, require_self_or_admin
from empulse.web.display import display_tz
from empulse.web.servers import client_for

logger = logging.getLogger("empulse.web.diary")

SEEN_SECONDS = 300  # that an answer of Emby is kept
SEEN_WAIT_SECONDS = 10  # for one server, so that a slow one does not hold up the titles of the others

router = APIRouter()


def _page(request: Request, user_id: str, whose: str | None = None):
    return templates.TemplateResponse(request, "diary.html", {"active": "diary", "user_id": user_id, "whose": whose})


# Takes the scope for the links of the page, and because a page with get_scope would offer a choice of the server
@router.get("/diary", dependencies=[Depends(get_full_scope)])
async def own_diary_page(request: Request):
    """The local admin has none, and chooses among those of all others."""
    if request.state.user.user_id != LOCAL_ADMIN:
        return _page(request, request.state.user.user_id)
    persons = await diary_db.get_persons_with_diary(get_db(), tuple(sorted(_running_plays(request))))
    return templates.TemplateResponse(request, "diaries.html", {"active": "diary", "persons": persons})


@router.get("/users/{user_id}/diary")
async def diary_page(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    db = get_db()
    if user_id in await persons_db.get_user_ids(db, request.state.user.user_id):
        return _page(request, user_id)
    person = await users_db.get_person(db, user_id)
    return _page(request, user_id, (person or {}).get("username") or t("Unknown"))


@cached_response
async def _remembered_diary(scope: PlayScope, user_id: str, tz: str):
    return JSONResponse(await diary_db.get_diary(get_db(), scope, user_id, tz))


@router.get("/api/users/{user_id}/diary")
async def diary_data(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    tz = display_tz(request)
    if running := await _running_plays_of(request, user_id):
        # Not remembered, because it is outdated soon and every play would leave another answer behind
        return JSONResponse(await diary_db.get_diary(get_db(), scope, user_id, tz, running))
    return await _remembered_diary(scope, user_id, tz)


def _running_plays(request: Request, user_ids: Container[str] | None = None) -> set[int]:
    """Their IDs in the history, of these users or everyone."""
    tracker = getattr(request.app.state, "state_tracker", None)
    sessions = tracker.get_unsaved_sessions() if tracker else []
    return history_ids([s for s in sessions if user_ids is None or s.get("user_id") in user_ids])


async def _running_plays_of(request: Request, user_id: str) -> set[int]:
    """Those of the person this user is."""
    return _running_plays(request, await persons_db.get_user_ids(get_db(), user_id))


async def _marked_as_played(request: Request, user_id: str) -> list[EmbyUsedItem] | None:
    """The movies this user has seen according to Emby, and one episode of each series. Empty if Emby does not answer,
    None if it takes long and still can."""
    client = client_for(request, user_id)
    if not client:
        return []

    async def load() -> list[EmbyUsedItem]:
        items = await client.get_items_marked_as_played(user_id)
        return list({(item.type, item.type == "Episode" and item.series_name or item.id): item for item in items}.values())

    try:
        # After that, the answer is still waited for and kept, so that it is there the next time
        async with asyncio.timeout(SEEN_WAIT_SECONDS):
            return await emby_cache.remember_for(client, ("seen", user_id), SEEN_SECONDS, load)
    except TimeoutError:
        return None
    except Exception as error:
        logger.warning("Seen according to Emby is left out: %s", type(error).__name__)
        return []


@router.get("/api/users/{user_id}/diary/seen")
async def seen_according_to_emby(request: Request, user_id: str, scope: PlayScope = Depends(get_full_scope)):
    """Apart from the diary, which does not wait for Emby. "is_late" if a server may have more titles soon."""
    if (forbidden := require_self_or_admin(request, scope, user_id)) is not None:
        return forbidden
    person = await persons_db.get_person_scope(get_db(), user_id)
    # Not those who are gone, because their server is closed to this person
    answers = await asyncio.gather(*(_marked_as_played(request, own_id) for own_id in person.present_ids))
    items = [item for answer in answers for item in answer or []]
    running = await _running_plays_of(request, user_id)
    titles = await diary_db.get_seen_according_to_emby(get_db(), scope, user_id, items, running)
    return JSONResponse({"titles": titles, "is_late": None in answers})
