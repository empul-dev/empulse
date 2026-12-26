"""Which Emby servers accept a name and password, without anyone having to say where they belong.

A server only gets passwords of names it has a user for. Nothing here tells the outside which servers exist: only
someone whose password several of them accepted is asked to choose, and only between those.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import aiosqlite
import httpx

from empulse.db import users as users_db
from empulse.emby.client import EmbyClient
from empulse.emby.server import UnknownServerError

logger = logging.getLogger("empulse.sign_in")

GRACE_SECONDS = 2  # for the other servers, once one has accepted the password
CHOICE_SECONDS = 300
MAX_CHOICES = 1000

Servers = dict[int, EmbyClient]  # by position in the config


@dataclass
class Answers:
    accepted: dict[int, dict] = field(default_factory=dict)  # by position, see EmbyClient.authenticate_user
    refused: set[int] = field(default_factory=set)
    problems: list[Exception] = field(default_factory=list)  # of servers that could not be asked


async def ask(client: EmbyClient, username: str, password: str) -> Answers:
    """The only server there is. It has the say about every name."""
    answers = Answers()
    await _collect(answers, {0: client}, lambda client: client.authenticate_user(username, password))
    return answers


async def ask_several(db: aiosqlite.Connection, servers: Servers, username: str, password: str) -> Answers:
    """First those known to have this user, then those that turn out to have one that is new."""
    async def ask_if_listed(client: EmbyClient) -> dict | None:
        names = {users_db.name_key(user.name) for user in await client.get_users()}
        return await client.authenticate_user(username, password) if users_db.name_key(username) in names else None

    answers = Answers()
    known = await users_db.get_servers_with_name(db, username)
    likely = {position: client for position, client in servers.items() if client.server_id in known}
    await _collect(answers, likely, lambda client: client.authenticate_user(username, password))
    if not answers.accepted:
        # Also if it is hopeless, so that every failure looks the same during an outage
        await _collect(answers, {p: c for p, c in servers.items() if p not in likely}, ask_if_listed)
    return answers


async def _collect(answers: Answers, servers: Servers, question: Callable[[EmbyClient], Awaitable[dict | None]]) -> None:
    tasks = {asyncio.ensure_future(question(client)): position for position, client in servers.items()}
    pending = set(tasks)
    try:
        while pending:
            done, pending = await asyncio.wait(
                pending, timeout=GRACE_SECONDS if answers.accepted else None, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            for task in done:
                _note(answers, tasks[task], task)
    finally:
        for task in pending:
            task.cancel()


def _note(answers: Answers, position: int, task: asyncio.Future) -> None:
    try:
        login = task.result()
    except (httpx.HTTPError, ValueError) as error:  # ValueError also for the error page of a proxy
        if isinstance(error, UnknownServerError):
            logger.error("Login refused: %s", error)
        else:
            logger.warning("Emby unavailable for auth: %s", type(error).__name__)
        answers.problems.append(error)
    else:
        if login:
            answers.accepted[position] = login
        else:
            answers.refused.add(position)


@dataclass(frozen=True)
class SignIn:
    """An Emby user whose password was right."""

    position: int
    user_id: str
    username: str
    is_admin: bool  # of Empulse
    server_id: str | None


class Choices:
    """Users who still have to say which server they mean. Each is offered once, for a short time."""

    def __init__(self):
        self._waiting: dict[str, tuple[float, dict[int, SignIn]]] = {}  # the oldest first

    def offer(self, sign_ins: list[SignIn]) -> str:
        now = time.monotonic()
        self._waiting = {key: entry for key, entry in self._waiting.items() if entry[0] > now}
        while len(self._waiting) >= MAX_CHOICES:
            del self._waiting[next(iter(self._waiting))]
        key = secrets.token_urlsafe(32)
        self._waiting[key] = now + CHOICE_SECONDS, {sign_in.position: sign_in for sign_in in sign_ins}
        return key

    def take(self, key: str, position: str) -> SignIn | None:
        expires, sign_ins = self._waiting.pop(key, (0.0, {}))
        if expires <= time.monotonic():
            return None
        return next((sign_in for p, sign_in in sign_ins.items() if str(p) == position), None)


choices = Choices()
