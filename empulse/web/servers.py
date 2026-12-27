"""Which Emby servers a request is about: the one that issued an ID, those someone may see or chose, and their names."""

from fastapi import Request

from empulse import database
from empulse.connections import Connections
from empulse.db import servers as servers_db
from empulse.emby.client import NOT_ASKED, EmbyClient
from empulse.play_scope import PlayScope

SERVER_COOKIE = "empulse_server"  # the number of the chosen server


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


def clients_for_login(request: Request) -> dict[int, EmbyClient]:
    """By position in the config."""
    if has_several_servers(request):
        return connections_of(request).login_clients()
    client = getattr(request.app.state, "emby_client", None)
    return {0: client} if client else {}


def client_for_server(request: Request, number: int | None) -> EmbyClient | None:
    servers = _by_number(request)
    return servers.get(number, servers.get(None))


def may_see_server(scope: PlayScope, client: EmbyClient) -> bool:
    return scope.is_everyone or any(client.owns(user_id) for user_id in scope.present_ids)


async def servers_to_ask(request: Request, scope: PlayScope) -> tuple[dict[int | None, EmbyClient], dict[str, str]]:
    """The connected servers a page is about, by number, and by name why the others are not connected."""
    servers = _by_number(request)
    if not has_several_servers(request):
        return servers, {}
    connections = connections_of(request)
    if scope.server in servers:
        return {scope.server: servers[scope.server]}, {}
    missing = {
        status.name or status.address: status.problem or NOT_ASKED for status in await connections.status()
        if status.position is not None and connections.clients[status.position] not in servers.values()
    }
    if scope.server is not None:
        name = connections.names[scope.server]
        return {}, {name: missing.get(name, NOT_ASKED)}
    return servers, missing


async def choosable_servers(request: Request, scope: PlayScope) -> dict[int, str]:
    """The names of the servers someone can choose from, by number. Empty if there is no choice."""
    # Everyone who is no admin has a user on one server only, unless they are linked
    if not has_several_servers(request) or (not scope.is_everyone and len(scope.present_ids) == 1):
        return {}
    servers = connections_of(request).choices()
    if not scope.is_everyone:
        own = set((await servers_db.get_numbers_of_users(database.get_db(), scope.present_ids)).values())
        servers = {number: name for number, name in servers.items() if number in own}
    return servers if len(servers) > 1 else {}


def shown_server_names(request: Request) -> dict[int, str]:
    """The names to put on plays, users and libraries. Empty if they are all from one server."""
    connections = connections_of(request)
    names = connections.names if connections else {}
    return names if len(names) > 1 and getattr(request.state, "chosen_server", None) is None else {}


def by_server(request: Request, libraries: list[dict]) -> list[tuple[str, list[dict]]]:
    """The libraries of each server under its name, which is empty if they are all from one."""
    names = shown_server_names(request)
    if not names:
        return [("", libraries)] if libraries else []
    groups: dict[int | None, list[dict]] = {}
    for library in libraries:
        groups.setdefault(library["server_id"], []).append(library)
    if len(groups) == 1:
        return [("", libraries)]
    return [
        (names.get(number) or "Unknown server", groups[number])
        for number in sorted(groups, key=lambda number: (number is None, number))
    ]


def clients_for(request: Request, scope: PlayScope) -> list[EmbyClient]:
    """The servers a page asks. Those that are down would only delay the answers of the others."""
    servers = _by_number(request)
    if not has_several_servers(request):
        # Another one can have replaced it since someone signed in. Until it is recognised, nobody knows
        return [client for client in servers.values()
                if scope.is_everyone or not client.is_recognised or may_see_server(scope, client)]
    clients = [
        client for number, client in servers.items()
        if scope.server in (None, number) and may_see_server(scope, client)
    ]
    return [client for client in clients if client.problem is None] or clients
