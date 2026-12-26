"""The Emby servers in the config: which one each address leads to, and how each is doing.

Every server is on its own here. One that does not answer, or cannot be told apart from
another, waits while the others keep running. It is tried again with every poll, or after some
minutes if its earlier plays could not be taken over.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal

import aiosqlite
import httpx

from empulse.db import libraries as libraries_db, servers as servers_db, users as users_db
from empulse.emby import client as emby_client
from empulse.emby.client import EmbyClient
from empulse.emby.server import DuplicateServerError, EmbyServer, KnownServer, ServerUsers, UnknownServerError
from empulse.safe_write import ChangeError

logger = logging.getLogger("empulse.connections")

TAKEOVER_RETRY_SECONDS = 300  # every attempt makes a backup of the whole database
START_SECONDS = 5  # a server that takes longer is recognised later

# disconnected: known, but not in the config any more. unmatched: it could still be one of the
# configured servers that have not answered since the start.
ServerState = Literal["connected", "unreachable", "refused", "disconnected", "unmatched"]


@dataclass(frozen=True)
class ServerStatus:
    state: ServerState
    name: str
    address: str
    version: str
    problem: str | None = None
    position: int | None = None  # in the config, for the connection test


async def sync_details(db: aiosqlite.Connection, client: EmbyClient, *, is_first: bool) -> None:
    """Store what a recognised server says about itself."""
    info = await client.get_server_info()
    name, version, address = (info.get(key) or "" for key in ("ServerName", "Version", "LocalAddress"))
    await servers_db.save_details(db, client.server_id, name, version, address)
    if is_first:  # the year in review and the settings of a single server show more of it
        await libraries_db.upsert_server_info(db, {
            "server_name": name, "version": version, "local_address": address,
            "wan_address": info.get("WanAddress") or "", "os": info.get("OperatingSystem") or "",
        })


class Connections:
    def __init__(
        self, configs: list[EmbyServer], db_factory: Callable[[], aiosqlite.Connection],
        give_prefix: servers_db.GivePrefix = servers_db.cannot_give_prefix,
    ):
        self._give_prefix = give_prefix
        self._get_db = db_factory
        self._configs = configs
        self.clients: list[EmbyClient] = []
        for position, config in enumerate(configs):
            client = emby_client.EmbyClient(config, partial(self._recognise, position))
            client.pinned = len(configs) > 1
            client.may_be_copy = partial(self._may_be_copy, position)
            self.clients.append(client)
        # By position in the config. An answer alone does not settle yet which known server it is.
        self._answered: dict[int, str] = {}  # with this ID
        self._recognised: dict[int, tuple[str, KnownServer]] = {}
        self._refused: set[int] = set()
        self._takeover_failed: dict[int, tuple[float, str]] = {}  # when to try again, and why it failed
        self._names: dict[int, str] = {}  # of every known server
        self._lock = asyncio.Lock()
        # New with each start, so that a login page from before it cannot lead to another server
        self._login_keys = [secrets.token_urlsafe(9) for _ in configs]

    @property
    def are_several(self) -> bool:
        return len(self.clients) > 1

    async def start(self) -> None:
        """Ask all servers at once, so that they are recognised in the order of the config.

        Without this, a single server is recognised with the first request."""
        self._names = {s["id"]: s["name"] for s in await servers_db.get_all(self._get_db()) if s["name"]}
        if not self.are_several:
            return
        answers = await asyncio.gather(
            *(client.public_info(timeout=START_SECONDS) for client in self.clients), return_exceptions=True)
        for position, info in enumerate(answers):
            if isinstance(info, Exception):
                self.clients[position].note_problem(info)
                logger.warning("%s is unreachable, Empulse starts without it", self._configs[position].base_url)
            elif isinstance(info, BaseException):
                raise info
            else:
                self._answered[position] = info.server_id
        for position, client in enumerate(self.clients):
            if position not in self._answered:
                continue
            try:
                await client.recognise(timeout=START_SECONDS, info=answers[position])
            except Exception as error:
                client.note_problem(error)
                logger.error("%s is not connected: %s", self._configs[position].base_url, client.problem)
            else:
                client.note_problem(None)

    async def _recognise(
        self, position: int, emby_id: str, load_users: Callable[[], Awaitable[ServerUsers]]
    ) -> KnownServer:
        if self._recognised.get(position, ("",))[0] == emby_id:
            return self._recognised[position][1]
        db = self._get_db()
        self._answered[position] = emby_id
        # Before the lock, or a slow server would hold up the others
        users = None if await servers_db.is_known(db, emby_id) else await load_users()

        async def loaded_users() -> ServerUsers:
            return users or await load_users()

        async with self._lock:
            twin = next((p for p, (known_id, _) in self._recognised.items() if p != position and known_id == emby_id), None)
            if twin is not None and twin > position:
                # This one was down. The order of the config decides, and logins need the first server.
                del self._recognised[twin]
                self._refused.add(twin)
                self.clients[twin].forget_server()
            elif twin is not None:
                self._refused.add(position)
                raise DuplicateServerError(
                    f"It has the same Emby server ID as {self.clients[twin].server_name} "
                    f"({self._configs[twin].base_url}). Both are the same server, or one is a copy of the other."
                )
            self._refused.discard(position)
            failed = self._takeover_failed.get(position)
            if failed and time.monotonic() < failed[0]:
                raise UnknownServerError(failed[1])
            others = [p for p in range(len(self.clients)) if p != position]
            try:
                known = await servers_db.recognise(
                    db, emby_id, loaded_users,
                    others=servers_db.OtherServers(
                        answered=frozenset(self._answered[p] for p in others if p in self._answered),
                        recognised=frozenset(self._recognised[p][0] for p in others if p in self._recognised),
                        is_complete=all(p in self._answered for p in others),
                    ),
                    is_first=position == 0,
                    give_prefix=self._give_prefix,
                )
            except ChangeError as error:
                message = f"Its earlier plays could not be taken over, so it is not connected. {error}"
                self._takeover_failed[position] = time.monotonic() + TAKEOVER_RETRY_SECONDS, message
                raise UnknownServerError(message) from error
            self._recognised[position] = emby_id, known
            if self._is_complete:
                await users_db.mark_users_of_disconnected_servers(db, [i for i, _ in self._recognised.values()])
            return known

    @property
    def _is_complete(self) -> bool:
        """Whether every configured server has shown which one it is, so that the others are disconnected."""
        return all(p in self._recognised or p in self._refused for p in range(len(self.clients)))

    def _may_be_copy(self, position: int) -> bool:
        if position not in self._recognised:
            return self.are_several
        return any(
            p not in self._recognised and p not in self._refused
            and self._answered.get(p) in (None, self._answered[position])
            for p in range(len(self.clients)) if p != position
        )

    async def mark_users_on_no_server(self) -> None:
        """Users from before servers were stored whom none of them has are removed users.

        As long as a server is missing, they could be from there."""
        db = self._get_db()
        user_ids = await users_db.get_users_without_server(db)
        if not user_ids or not self._is_complete:
            return
        recognised = dict(self._recognised)
        if {s["id"] for s in await servers_db.get_all(db)} != {known.number for _, known in recognised.values()}:
            return
        existing = set()
        try:
            for position, (_, known) in recognised.items():
                for user in await self.clients[position].get_users():
                    existing |= {user.id, known.strip_prefix(user.id)}
        except (httpx.HTTPError, ValueError) as error:  # tried again with the next sync
            logger.warning("Could not ask every server for its users: %s", error)
            return
        # Their IDs have no prefix, so they fit best to a server without one
        server_id = next((i for i, known in recognised.values() if not known.id_prefix), recognised[min(recognised)][0])
        await users_db.mark_as_removed(db, [i for i in user_ids if i not in existing], server_id)

    @property
    def by_number(self) -> dict[int, EmbyClient]:
        return {known.number: self.clients[p] for p, (_, known) in self._recognised.items()}

    def client_of(self, emby_id: str | None) -> EmbyClient | None:
        """The connected server with this ID."""
        return next((self.clients[p] for p, (known_id, _) in self._recognised.items() if known_id == emby_id), None)

    def login_servers(self) -> dict[str, str]:
        """The names of the servers someone can sign in to, by the key that the login page sends back."""
        known = self.names
        names = [
            known[self._recognised[position][1].number] if position in self._recognised
            else client.server_name or f"Server {position + 1}"
            for position, client in enumerate(self.clients)
        ]
        return {
            key: name if names.count(name) == 1 else f"{name} ({position + 1})"
            for position, (key, name) in enumerate(zip(self._login_keys, names)) if position not in self._refused
        }

    def choices(self) -> dict[int, str]:
        """The names of the servers a page can be limited to, by number: those in the config, and
        until each of them has shown which one it is, also every other known one."""
        return {n: name for n, name in sorted(self.names.items()) if n in self.by_number or not self._is_complete}

    def client_for_login(self, key: str) -> EmbyClient | None:
        return self.clients[self._login_keys.index(key)] if key in self._login_keys else None

    @property
    def names(self) -> dict[int, str]:
        """A different name for each known server, also for disconnected ones."""
        names = self._names | {n: c.server_name for n, c in self.by_number.items() if c.server_name}
        given = list(names.values())
        return {n: name if given.count(name) == 1 else f"{name} ({n})" for n, name in names.items()}

    async def test(self, position: int) -> None:
        """Ask the server right now. The outcome is in its status."""
        client = self.clients[position]
        try:
            await client.recognise(timeout=START_SECONDS)
            await sync_details(self._get_db(), client, is_first=position == 0)
        except Exception as error:
            client.note_problem(error)
            logger.warning("Connection test of %s failed: %s", self._configs[position].base_url, client.problem)
        else:
            client.note_problem(None)

    async def status(self) -> list[ServerStatus]:
        """The configured servers in their order, then those that are only known."""
        known = {s["id"]: s for s in await servers_db.get_all(self._get_db())}
        names = self.names
        found = []
        for position, client in enumerate(self.clients):
            recognised = self._recognised.get(position)
            number = recognised[1].number if recognised else None
            if number is None and not self.are_several and len(known) == 1:
                [number] = known  # nothing else it could be, unless its address changed
            details = known.pop(number, {})
            problem = client.problem if self._configs[position].api_key else "The API key is missing."
            state: ServerState = "unreachable" if problem else "connected"
            if position in self._refused:
                state = "refused"
            found.append(ServerStatus(
                state, names.get(number) or client.server_name, self._configs[position].base_url,
                details.get("version") or "", problem, position,
            ))
        rest: ServerState = "disconnected" if self._is_complete else "unmatched"
        found += [
            ServerStatus(rest, names.get(s["id"]) or s["emby_id"], s["address"] or "", s["version"] or "")
            for s in known.values()
        ]
        return found

    async def close(self) -> None:
        await asyncio.gather(*(client.close() for client in self.clients))
