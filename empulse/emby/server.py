"""An Emby server: how to reach it, and how its IDs are told apart from those of other servers."""

import re
from dataclasses import dataclass, field
from typing import NamedTuple

# The prefix that recognise() in db/servers.py gives. Emby's own IDs are numbers or hexadecimal.
_FURTHER_SERVER = re.compile(r"s\d+-")


class UnknownServerError(ValueError):
    """Emby answered, but not in a way that shows which server it is."""


@dataclass(frozen=True)
class EmbyServer:
    url: str
    api_key: str = field(default="", repr=False)

    @property
    def base_url(self) -> str:
        return self.url.rstrip("/")


class ServerUsers(NamedTuple):
    """Users of a server, with the IDs Emby itself uses."""

    ids: list[str]
    is_complete: bool  # False if Emby does not list them, and only the one who logs in is known


@dataclass(frozen=True)
class KnownServer:
    """A row of the table servers. See docs/adr/0005-ids-carry-their-server.md."""

    id: int | None
    id_prefix: str  # empty for servers from before several were supported

    def add_prefix(self, emby_id: str | None) -> str | None:
        """The ID everything outside of EmbyClient uses."""
        return f"{self.id_prefix}{emby_id}" if emby_id else emby_id

    def strip_prefix(self, own_id: str) -> str | None:
        """The ID Emby uses. None if it belongs to another server."""
        if self.id_prefix:
            return own_id[len(self.id_prefix):] if own_id.startswith(self.id_prefix) else None
        return None if _FURTHER_SERVER.match(own_id) else own_id
