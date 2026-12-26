"""Whose plays a page, chart or export may read, and what of which servers."""

from dataclasses import dataclass, replace

from empulse.emby.server import is_same_server


@dataclass(frozen=True)
class PlayScope:
    """The plays a query may read. Part of the key of every cached result, so it must stay hashable.

    A query puts *sql* behind a condition of its own, and *params* in the same place among the
    parameters. What someone may see needs no condition for the servers, because all plays of a user
    are on theirs. Another limit, such as the server someone chose, belongs in here.
    """

    user_id: str | None = None  # None means everyone's
    server: int | None = None  # the number of the chosen server, None means all. Says nothing about access

    @property
    def is_everyone(self) -> bool:
        """Whether they are an admin, also one who chose a server."""
        return self.user_id is None

    @property
    def sql(self) -> str:
        return ("" if self.is_everyone else " AND user_id = ?") + ("" if self.server is None else " AND server_id = ?")

    @property
    def params(self) -> list[str | int]:
        return [value for value in (self.user_id, self.server) if value is not None]

    def may_see(self, owner_id: str | None) -> bool:
        """Whether an item, library or user is on a server they have a user on. The IDs tell, also
        while that server is down or disconnected. The chosen server does not matter."""
        return self.is_everyone or is_same_server(owner_id or "", self.user_id)

    def includes(self, user_id: str | None, server: int | None) -> bool:
        return (self.is_everyone or user_id == self.user_id) and self.server in (None, server)

    def narrowed_to(self, user_id: str) -> "PlayScope":
        """Only the plays of this user, if given. Someone limited to their own keeps those."""
        return replace(self, user_id=user_id) if user_id and self.is_everyone else self


EVERYONE = PlayScope()
