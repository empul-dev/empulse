"""Route an opaque item, library or user ID to the Emby that issued it."""

from fastapi import Request

from empulse.emby.client import EmbyClient


def client_for(request: Request, owner_id: str) -> EmbyClient | None:
    state = request.app.state
    for known, client in getattr(state, "server_clients", {}).values():
        if known.strip_prefix(owner_id) is not None:
            return client
    # In single-server mode recognition is lazy. The client also rejects foreign IDs.
    return getattr(state, "emby_client", None)


def clients_for(request: Request) -> list[EmbyClient]:
    state = request.app.state
    servers = getattr(state, "server_clients", {})
    if servers:
        return [client for _, client in servers.values()]
    return [state.emby_client] if getattr(state, "emby_client", None) else []
