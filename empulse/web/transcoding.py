"""The page "Transcoding": what makes the servers convert video. For admins."""

from fastapi import APIRouter, Depends, Request

from empulse import database
from empulse.app import templates
from empulse.db.transcoding import get_transcode_causes
from empulse.models import HistoryRecord
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.transcode_causes import MIN_PLAYS
from empulse.web.deps import admin_only, get_period, get_scope

router = APIRouter(dependencies=[Depends(admin_only)])


@router.get("/transcoding", dependencies=[Depends(get_scope)])  # for the selector, the causes follow on their own
async def transcoding_page(request: Request):
    return templates.TemplateResponse(request, "transcoding.html", {"active": "transcoding"})


@router.get("/api/transcode-causes")
async def transcode_causes(
    request: Request, scope: PlayScope = Depends(get_scope), period: Period = Depends(get_period)
):
    found = await get_transcode_causes(database.get_db(), scope, period)
    for cause in found.causes:
        cause.latest = [HistoryRecord(**play) for play in cause.latest]
    return templates.TemplateResponse(request, "partials/transcode_causes.html", {
        "found": found, "period": period, "min_plays": MIN_PLAYS,
    })
