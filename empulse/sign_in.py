"""Which Emby servers accept a name and password, without anyone having to say where they belong.

With several servers, one only gets passwords of names it had a user for when it last listed them, or lists now.
Nothing here tells the outside which servers exist: only someone whose password several of them accepted is asked to
choose, and only between those.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import Any

import aiosqlite
import httpx

from empulse.db import users as users_db
from empulse.emby.client import EmbyClient
from empulse.emby.server import UnknownServerError

logger = logging.getLogger("empulse.sign_in")

GRACE_SECONDS = 2  # for the other servers, once one has accepted the password
CHOICE_SECONDS = 300
MAX_WAITING = 1000

Servers = dict[int, EmbyClient]  # by position in the config


@dataclass(frozen=True)
class SignIn:
    """An Emby user whose password was right."""

    position: int
    user_id: str
    username: str
    is_admin: bool  # of Empulse
    server_id: str | None


@dataclass
class Answers:
    accepted: dict[int, SignIn] = field(default_factory=dict)
    refused: set[int] = field(default_factory=set)  # also those without a user of this name
    problems: dict[int, Exception] = field(default_factory=dict)  # of servers that could not be asked


async def ask_only_server(client: EmbyClient, username: str, password: str) -> Answers:
    """It has the say about every name."""
    answers = Answers()
    await _collect(answers, {0: client.authenticate_user(username, password)})
    return answers


async def ask_several(db: aiosqlite.Connection, servers: Servers, username: str, password: str) -> Answers:
    """First those known to have this user, then those that turn out to have one that is new."""
    async def check(client: EmbyClient) -> dict | None:
        try:
            return await client.authenticate_user(username, password)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 403:  # disabled in Emby, which must look like a wrong password
                return None
            raise

    async def check_if_listed(client: EmbyClient) -> dict | None:
        names = {users_db.name_key(user.name) for user in await client.get_users()}
        return await check(client) if users_db.name_key(username) in names else None

    async def only_list(client: EmbyClient) -> None:
        await client.get_users()

    answers = Answers()
    known = await users_db.get_servers_with_name(db, username)
    likely = {position for position, client in servers.items() if client.server_id in known}
    await _collect(answers, {p: check(servers[p]) for p in likely})
    if not answers.accepted:
        # Every server lists its users, also where that is hopeless. Otherwise an outage or a wrong API key
        # would show in the answer for some names only. Nobody waits for the same server twice, for the same reason.
        await _collect(answers, {
            p: (only_list if p in likely else check_if_listed)(client)
            for p, client in servers.items() if p not in answers.problems
        })
    return answers


_late: set[asyncio.Future] = set()  # keeps them from being collected


async def _collect(answers: Answers, questions: dict[int, Coroutine[Any, Any, dict | None]]) -> None:
    """Without waiting long for the others once a server has accepted. Those are not cancelled, because
    they could be about to store which server they are."""
    tasks = {asyncio.ensure_future(question): position for position, question in questions.items()}
    for task in tasks:
        _late.add(task)
        task.add_done_callback(_forget)
    pending = set(tasks)
    while pending:
        done, pending = await asyncio.wait(
            pending, timeout=GRACE_SECONDS if answers.accepted else None, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            break
        for task in done:
            _note(answers, tasks[task], task)


def _forget(task: asyncio.Future) -> None:
    _late.discard(task)
    if not task.cancelled():
        task.exception()  # or asyncio complains that nobody looked at it


def _note(answers: Answers, position: int, task: asyncio.Future) -> None:
    try:
        login = task.result()
    except (httpx.HTTPError, ValueError) as error:  # ValueError also for the error page of a proxy
        if isinstance(error, UnknownServerError):
            logger.error("Login refused: %s", error)
        else:
            logger.warning("Emby unavailable for auth: %s", type(error).__name__)
        answers.problems[position] = error
    else:
        if login:
            answers.accepted[position] = SignIn(
                position, login["user_id"], login["username"],
                is_admin=login["is_admin"] and position == 0, server_id=login.get("server_id"),
            )
        else:
            answers.refused.add(position)


class WaitingSignIns:
    """Users who still have to say which server they mean. Each is offered once, for a short time."""

    def __init__(self):
        self._waiting: dict[str, tuple[float, list[SignIn]]] = {}  # the oldest first

    def add(self, sign_ins: list[SignIn]) -> str:
        """The key that the login page sends back."""
        now = time.monotonic()
        self._waiting = {key: entry for key, entry in self._waiting.items() if entry[0] > now}
        while len(self._waiting) >= MAX_WAITING:
            del self._waiting[next(iter(self._waiting))]
        key = secrets.token_urlsafe(32)
        self._waiting[key] = now + CHOICE_SECONDS, sign_ins
        return key

    def take(self, key: str, position: int | None) -> SignIn | None:
        expires, sign_ins = self._waiting.pop(key, (0.0, []))
        if expires <= time.monotonic():
            return None
        return next((sign_in for sign_in in sign_ins if sign_in.position == position), None)


waiting_sign_ins = WaitingSignIns()
