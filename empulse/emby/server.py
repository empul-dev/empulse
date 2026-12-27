"""An Emby server: how to reach it, and how its IDs are told apart from those of other servers."""

import re
from dataclasses import dataclass, field
from typing import NamedTuple

PREFIX_FORMAT = "s%d-"  # Emby gives numbers and hexadecimal IDs, which never begin like this
_ANY_PREFIX = re.compile(PREFIX_FORMAT.replace("%d", r"\d+"))


def _prefix_of(prefixed_id: str) -> str:
    found = _ANY_PREFIX.match(prefixed_id)
    return found.group() if found else ""


def is_same_server(prefixed_id: str, other_id: str) -> bool:
    return _prefix_of(prefixed_id) == _prefix_of(other_id)


class UnknownServerError(ValueError):
    """Emby answered, but not in a way that shows which server it is."""


class DuplicateServerError(UnknownServerError):
    """Another configured address already leads to a server with this ID, so IDs would not tell them apart."""


@dataclass(frozen=True)
class EmbyServer:
    url: str
    api_key: str = field(default="", repr=False)
    external_url: str = ""  # where browsers find it, if that is another address

    @property
    def base_url(self) -> str:
        return self.url.rstrip("/")

    @property
    def link_url(self) -> str:
        return (self.external_url or self.url).rstrip("/")


class ServerUsers(NamedTuple):
    """Users of a server, with the IDs Emby has for them."""

    ids: list[str]
    is_complete: bool  # False if Emby does not list them, and only the one who logs in is known


@dataclass(frozen=True)
class KnownServer:
    """A row of the table servers. See docs/adr/0005-ids-carry-their-server.md."""

    number: int | None
    id_prefix: str  # empty for servers from before several were supported

    def add_prefix(self, emby_id: str | None) -> str | None:
        """The ID everything outside of EmbyClient uses."""
        return f"{self.id_prefix}{emby_id}" if emby_id else emby_id

    def strip_prefix(self, prefixed_id: str) -> str | None:
        """The ID Emby uses. None if it belongs to another server."""
        if self.id_prefix:
            return prefixed_id[len(self.id_prefix):] if prefixed_id.startswith(self.id_prefix) else None
        return None if _ANY_PREFIX.match(prefixed_id) else prefixed_id
