"""Settings: link users who are the same person, and undo it."""

from collections import defaultdict

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from starlette.responses import Response

from empulse import database
from empulse.app import templates
from empulse.db import users as users_db
from empulse.i18n import message_of, t
from empulse.linked_users import LinkedUsers
from empulse.models import PersonInfo, UserInfo
from empulse.play_scope import EVERYONE
from empulse.safe_write import ChangeError
from empulse.web.deps import admin_only

router = APIRouter(prefix="/linked-users", dependencies=[Depends(admin_only)])


def get_linked_users(request: Request) -> LinkedUsers:
    service = getattr(request.app.state, "linked_users", None)
    if service is None:  # in-memory database
        raise HTTPException(status_code=503)
    return service


def _with_equal_names(users: list[UserInfo]) -> list[list[UserInfo]]:
    by_name = defaultdict(list)
    for user in users:
        if user.username:
            by_name[user.username.casefold()].append(user)
    return [same for same in by_name.values() if len(same) > 1]


async def _show(request: Request, error: str = "") -> Response:
    found = [PersonInfo(**row) for row in await users_db.get_all_users(database.get_db(), EVERYONE, "user", "asc")]
    single = [person.users[0] for person in found if len(person.users) == 1]
    return templates.TemplateResponse(request, "partials/linked_users.html", {
        "persons": [person for person in found if len(person.users) > 1],
        "suggestions": _with_equal_names(single), "users": single, "error": error,
    })


@router.get("")
async def list_linked_users(request: Request):
    return await _show(request)


@router.post("")
async def link(
    request: Request, user_ids: list[str] = Form([]), service: LinkedUsers = Depends(get_linked_users)
):
    try:
        await service.link(user_ids)
    except ChangeError as error:
        return await _show(request, t(message_of(error)))
    return await _show(request)


@router.delete("/{user_id}")
async def unlink(request: Request, user_id: str, service: LinkedUsers = Depends(get_linked_users)):
    try:
        await service.unlink(user_id)
    except ChangeError as error:
        return await _show(request, t(message_of(error)))
    return await _show(request)
