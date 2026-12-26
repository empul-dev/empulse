"""Route an opaque item, library or user ID to the Emby that issued it."""

from fastapi import Request

from empulse.emby.client import EmbyClient


def client_for(request: Request, owner_id: str) -> EmbyClient | None:
    state = request.app.state
    servers = getattr(state, "server_clients", {})
    if servers:
        return next((client for client in servers.values() if client.owns(owner_id)), None)
    # In single-server mode recognition is lazy. The client also rejects foreign IDs.
    return getattr(state, "emby_client", None)


def clients_for(request: Request) -> list[EmbyClient]:
    state = request.app.state
    servers = getattr(state, "server_clients", {})
    if servers:
        return list(servers.values())
    return [state.emby_client] if getattr(state, "emby_client", None) else []
