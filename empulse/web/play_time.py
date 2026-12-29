"""Settings partials to check, repair and undo overcounted play time."""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import Response

from empulse.app import templates
from empulse.database import MIN_PLAY_SECONDS
from empulse.i18n import message_of, t
from empulse.play_time_repair import PlayTimeRepair
from empulse.safe_write import ChangeError
from empulse.web.deps import admin_only

router = APIRouter(prefix="/play-time", dependencies=[Depends(admin_only)])


def get_repair(request: Request) -> PlayTimeRepair:
    repair = getattr(request.app.state, "play_time_repair", None)
    if repair is None:  # in-memory database
        raise HTTPException(status_code=503)
    return repair


def _result(request: Request, **context) -> Response:
    # Tells the list of repairs on the page to reload.
    return templates.TemplateResponse(
        request, "partials/play_time_result.html", context,
        headers={"HX-Trigger": "play-time-changed"},
    )


@router.get("/check")
async def check(request: Request, repair: PlayTimeRepair = Depends(get_repair)):
    return templates.TemplateResponse(
        request, "partials/play_time_check.html", {"found": await repair.check(), "min_minutes": MIN_PLAY_SECONDS // 60},
    )


@router.get("/repairs")
async def list_repairs(request: Request, repair: PlayTimeRepair = Depends(get_repair)):
    return templates.TemplateResponse(
        request, "partials/play_time_repairs.html", {"repairs": await repair.log()}
    )


@router.post("/repairs")
async def start_repair(request: Request, repair: PlayTimeRepair = Depends(get_repair)):
    try:
        return _result(request, action="repair", done=await repair.repair())
    except ChangeError as error:
        return _result(request, error=t(message_of(error)))


@router.get("/repairs/{repair_id}")
async def show_repair(
    request: Request, repair_id: int, repair: PlayTimeRepair = Depends(get_repair)
):
    changes = await repair.changes(repair_id)
    if not changes:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(
        request, "partials/play_time_plays.html", {"plays": changes}
    )


@router.post("/repairs/{repair_id}/undo")
async def undo_repair(
    request: Request, repair_id: int, repair: PlayTimeRepair = Depends(get_repair)
):
    try:
        done = await repair.undo(repair_id)
    except ChangeError as error:
        return _result(request, error=t(message_of(error)))
    if done is None:
        raise HTTPException(status_code=404)
    return _result(request, action="undo", done=done)
