"""The page "Transcoding": what makes the servers convert video. For admins."""

import asyncio
import logging

from fastapi import APIRouter, Depends, Request

from empulse import database
from empulse.app import templates
from empulse.db.transcoding import get_transcode_causes
from empulse.emby.cache import remember_for
from empulse.emby.client import NOT_ASKED, EmbyClient
from empulse.formatting import _bitrate
from empulse.models import HistoryRecord
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.transcode_causes import BITRATE, MIN_PLAYS, Cause, describe, steps
from empulse.web.deps import admin_only, get_period, get_scope
from empulse.web.servers import client_for, shown_server_names

logger = logging.getLogger("empulse.web.transcoding")
router = APIRouter(dependencies=[Depends(admin_only)])

LIMIT_SECONDS = 60  # a limit that was changed in Emby shows soon
WAIT_SECONDS = 3  # the page is useful without the limits


async def _ask_for_limits(client: EmbyClient) -> dict[str, tuple[str, int]]:
    """The name and limit of each user who has one. Nothing if Emby does not answer."""
    async def load() -> dict[str, tuple[str, int]]:
        return {
            user.id: (user.name, user.policy.remote_bitrate_limit) for user in await client.get_users()
            if user.policy and (user.policy.remote_bitrate_limit or 0) > 0
        }

    try:
        async with asyncio.timeout(WAIT_SECONDS):
            return await remember_for(client, ("bitrate limits",), LIMIT_SECONDS, load)
    except Exception as error:
        logger.warning("The bitrate limits of %s are left out: %s", client.base_url, type(error).__name__)
        return {}


async def _get_limits(request: Request, causes: list[Cause]) -> dict[str, str]:
    """As text for each user with plays from outside that exceeded a bitrate."""
    users = dict(user for cause in causes if BITRATE in cause.reasons for user in cause.users_outside)
    # One that is known to be down would only delay the page
    clients = {
        client for user_id in users if (client := client_for(request, user_id)) and client.problem in (None, NOT_ASKED)
    }
    known = {}
    for answer in await asyncio.gather(*map(_ask_for_limits, clients)):
        known |= answer
    server_names = shown_server_names(request)
    limits = {}
    for user_id, server in users.items():
        if user_id in known:
            name, limit = known[user_id]
            suffix = f" · {server_names[server]}" if server in server_names else ""
            limits[user_id] = f"{name}{suffix} {_bitrate(limit)}"
    return limits


@router.get("/transcoding", dependencies=[Depends(get_scope)])  # for the selector, the causes follow on their own
async def transcoding_page(request: Request):
    return templates.TemplateResponse(request, "transcoding.html", {"active": "transcoding"})


@router.get("/api/transcode-causes")
async def transcode_causes(
    request: Request, scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)
):
    found = await get_transcode_causes(database.get_db(), scope, period)
    limits = await _get_limits(request, found.causes)
    for cause in found.causes:
        cause.latest = [HistoryRecord(**play) for play in cause.latest]
    return templates.TemplateResponse(request, "partials/transcode_causes.html", {
        "found": found, "period": period, "min_plays": MIN_PLAYS,
        "facts": [list(map(describe, cause.facts)) for cause in found.causes],
        "steps": [steps(cause, limits) for cause in found.causes],
    })
