"""Whose plays a page, chart or export may read, and what of which servers."""

from dataclasses import dataclass, replace

from empulse.emby.server import is_same_server


@dataclass(frozen=True)
class PlayScope:
    """The plays a query may read. Part of the key of every cached result, so it must stay hashable.

    A query puts *sql* behind a condition of its own, and *params* in the same place among the
    parameters. It needs no condition for the servers, because all plays of a user are on theirs.
    Another limit, such as a server someone chose, belongs in here.
    """

    user_id: str | None = None  # None means everyone's

    @property
    def is_everyone(self) -> bool:
        return self.user_id is None

    @property
    def sql(self) -> str:
        return "" if self.is_everyone else " AND user_id = ?"

    @property
    def params(self) -> list[str]:
        return [] if self.is_everyone else [self.user_id]

    def may_see(self, owner_id: str | None) -> bool:
        """Whether an item, library or user is on a server they have a user on. The IDs tell, also
        while that server is down or disconnected."""
        return self.is_everyone or is_same_server(owner_id or "", self.user_id)

    def includes(self, user_id: str | None) -> bool:
        return self.is_everyone or user_id == self.user_id

    def narrowed_to(self, user_id: str) -> "PlayScope":
        """Only the plays of this user, if given. Someone limited to their own keeps those."""
        return replace(self, user_id=user_id) if user_id and self.is_everyone else self


EVERYONE = PlayScope()
