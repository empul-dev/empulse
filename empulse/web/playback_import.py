"""Import from Playback Reporting: the panel on the dashboard and the settings partials."""

from collections import Counter
from datetime import date

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import Response

from empulse.app import templates
from empulse.database import MIN_PLAY_SECONDS, get_db
from empulse.db import history as history_db, stats as stats_db
from empulse.i18n import message_of, t
from empulse.period import Period, _local_date
from empulse.play_scope import PlayScope
from empulse.playback_import import PlaybackImport
from empulse.safe_write import ChangeError
from empulse.web.deps import admin_only, get_scope
from empulse.web.display import display_tz
from empulse.web.servers import client_for_server

router = APIRouter(prefix="/playback-import", dependencies=[Depends(admin_only)])


def get_import(request: Request) -> PlaybackImport:
    service = getattr(request.app.state, "playback_import", None)
    if service is None:  # in-memory database
        raise HTTPException(status_code=503)
    return service


async def offers_import(request: Request, db: aiosqlite.Connection, scope: PlayScope) -> bool:
    """Whether the dashboard asks the plugin for plays. Only the panel itself does, to not delay the page."""
    return (
        scope.is_everyone
        and getattr(request.app.state, "playback_import", None) is not None
        # The import is from the first server
        and (scope.server is None or client_for_server(request, scope.server) is request.app.state.emby_client)
        and not await history_db.has_imported_plays(db)
    )


@router.get("/timeline")
async def timeline(
    request: Request, service: PlaybackImport = Depends(get_import), scope: PlayScope = Depends(get_scope)
):
    try:
        found = await service.recent_check()
    except ChangeError:  # the settings show why
        return Response(status_code=204)
    if not found.plays:
        return Response(status_code=204)
    tz = display_tz(request)
    first = date.fromisoformat(_local_date(min(p.started_at for p in found.plays).isoformat(), tz))
    today = Period.last(1, tz).last_day
    period = Period((today - first).days + 1, tz, today)  # can be longer than the graphs offer
    imported = Counter(
        _local_date(p.started_at.isoformat(), tz) for p in found.plays if p.duration_seconds >= MIN_PLAY_SECONDS
    )
    own = {r["date"]: r["plays"] for r in await stats_db.get_plays_per_day(get_db(), scope, period)}
    days = [{"date": d, "imported": imported[d], "own": own.get(d, 0)} for d in period.day_keys()]
    return templates.TemplateResponse(
        request, "partials/playback_import_timeline.html", {"found": found, "days": days}
    )


@router.get("/check")
async def check(request: Request, recent: bool = False, service: PlaybackImport = Depends(get_import)):
    try:
        found = await (service.recent_check() if recent else service.check())
    except ChangeError as error:
        return _result(request, error=t(message_of(error)))
    return templates.TemplateResponse(
        request, "partials/playback_import_check.html", {"found": found, "min_minutes": MIN_PLAY_SECONDS // 60}
    )


@router.get("/imports")
async def list_imports(request: Request, service: PlaybackImport = Depends(get_import)):
    return templates.TemplateResponse(
        request, "partials/playback_import_list.html", {"imports": await service.log()}
    )


@router.post("/imports")
async def start_import(request: Request, service: PlaybackImport = Depends(get_import)):
    try:
        entry = await service.run()
    except ChangeError as error:
        return _result(request, error=t(message_of(error)))
    return _result(request, action="imported", count=entry.play_count if entry else 0)


@router.delete("/imports")
async def remove_imports(request: Request, service: PlaybackImport = Depends(get_import)):
    try:
        count = await service.remove()
    except ChangeError as error:
        return _result(request, error=t(message_of(error)))
    return _result(request, action="removed", count=count or 0)


def _result(request: Request, **context) -> Response:
    # Tells the list of imports on the page to reload.
    return templates.TemplateResponse(
        request, "partials/playback_import_result.html", context,
        headers={"HX-Trigger": "playback-import-changed"},
    )
