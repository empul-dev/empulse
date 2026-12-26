"""Route an opaque item, library or user ID to the Emby that issued it."""

import asyncio
import logging
from collections.abc import Awaitable, Iterable
from typing import TypeVar

from fastapi import Request

from empulse.connections import Connections
from empulse.emby.client import EmbyClient

logger = logging.getLogger("empulse.web.servers")

T = TypeVar("T")


def connections_of(request: Request) -> Connections | None:
    """None only if the app was not started, as in tests."""
    return getattr(request.app.state, "connections", None)


def has_several_servers(request: Request) -> bool:
    connections = connections_of(request)
    return connections is not None and connections.are_several


def _by_number(request: Request) -> dict[int | None, EmbyClient]:
    if has_several_servers(request):
        return connections_of(request).by_number
    # A single server is recognised with the first request. The client also rejects foreign IDs.
    client = getattr(request.app.state, "emby_client", None)
    return {None: client} if client else {}


def client_for(request: Request, owner_id: str) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(None) or next((client for client in servers.values() if client.owns(owner_id)), None)


def client_for_server(request: Request, number: int | None) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(number, servers.get(None))


def clients_for(request: Request) -> list[EmbyClient]:
    """The servers a page asks. Those that are down would only delay the answers of the others."""
    clients = list(_by_number(request).values())
    if len(clients) == 1:
        return clients
    return [client for client in clients if client.problem is None] or clients


async def gather_answers(requests: Iterable[Awaitable[T]]) -> list[T]:
    """Those that arrive. Raises the first error if none does."""
    answers = await asyncio.gather(*requests, return_exceptions=True)
    found = [answer for answer in answers if not isinstance(answer, BaseException)]
    for error in answers:
        if isinstance(error, BaseException):
            if not found or not isinstance(error, Exception):
                raise error
            logger.warning("One Emby server is left out: %s", type(error).__name__)
    return found
