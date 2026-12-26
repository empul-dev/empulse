"""Route an opaque item, library or user ID to the Emby that issued it."""

from fastapi import Request

from empulse.connections import Connections
from empulse.emby.client import EmbyClient
from empulse.play_scope import PlayScope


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
    """Whether someone may see the ID is checked before, see require_visible."""
    servers = _by_number(request)
    return servers.get(None) or next((client for client in servers.values() if client.owns(owner_id)), None)


def client_for_login(request: Request, key: str) -> EmbyClient | None:
    """The only server that may see the password. None if there are several and none was chosen."""
    if has_several_servers(request):
        return connections_of(request).client_for_login(key)
    return getattr(request.app.state, "emby_client", None)


def client_for_server(request: Request, number: int | None) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(number, servers.get(None))


def may_see_server(scope: PlayScope, client: EmbyClient) -> bool:
    return scope.is_everyone or client.owns(scope.user_id)


def clients_for(request: Request, scope: PlayScope) -> list[EmbyClient]:
    """The servers a page asks. Those that are down would only delay the answers of the others."""
    clients = list(_by_number(request).values())
    if not has_several_servers(request):
        return clients
    clients = [client for client in clients if may_see_server(scope, client)]
    return [client for client in clients if client.problem is None] or clients
