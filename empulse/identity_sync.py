"""Base of the background syncs that match the history to the libraries of all servers."""

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import TypeVar

import aiosqlite

from empulse.emby.answers import gather_answers
from empulse.emby.client import EmbyClient
from empulse.emby.server import DuplicateServerError

logger = logging.getLogger("empulse.identity_sync")

SYNC_INTERVAL = 3600
RETRY_INTERVAL = 300

T = TypeVar("T")


class IdentitySync(ABC):
    name: str

    def __init__(self, clients: list[EmbyClient], db_factory: Callable[[], aiosqlite.Connection]):
        self.clients = clients
        self.get_db = db_factory
        self.is_complete = False  # whether another try would find nothing new

    @abstractmethod
    async def sync(self) -> int:
        """Returns the number of identities that were added, changed or removed."""

    async def run(self) -> None:
        """Sync every hour, and sooner after a server was missing. A long outage of one server must
        not load the whole libraries of the others all the time, so the wait doubles."""
        retry = RETRY_INTERVAL
        while True:
            try:
                await self.sync()
            except Exception as e:
                logger.warning("%s identity sync failed, nothing changed: %s", self.name, type(e).__name__)
                delay = RETRY_INTERVAL
            else:
                delay = SYNC_INTERVAL if self.is_complete else retry
                retry = RETRY_INTERVAL if self.is_complete else min(2 * retry, SYNC_INTERVAL)
            await asyncio.sleep(delay)

    async def ask_servers(self, load: Callable[[EmbyClient], Awaitable[T]]) -> list[T]:
        """The answers that arrive. Raises the first error if none does."""
        missing = []

        async def ask(client: EmbyClient) -> T:
            try:
                return await load(client)
            except Exception as error:
                if not isinstance(error, DuplicateServerError):  # that takes a change of the config
                    missing.append(client)
                raise

        answers = await gather_answers(ask(client) for client in self.clients)
        self.is_complete = not missing
        return answers
