"""Route an opaque item, library or user ID to the Emby that issued it."""

from fastapi import Request

from empulse.emby.client import EmbyClient


def _by_number(request: Request) -> dict[int | None, EmbyClient]:
    state = request.app.state
    servers = getattr(state, "server_clients", {})
    if servers:
        return servers
    # In single-server mode recognition is lazy. The client also rejects foreign IDs.
    client = getattr(state, "emby_client", None)
    return {None: client} if client else {}


def client_for(request: Request, owner_id: str) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(None) or next((client for client in servers.values() if client.owns(owner_id)), None)


def client_for_server(request: Request, number: int | None) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(number, servers.get(None))


def clients_for(request: Request) -> list[EmbyClient]:
    return list(_by_number(request).values())
