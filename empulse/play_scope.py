"""Whose plays a page, chart or export may read, and what of which servers."""

from dataclasses import dataclass, replace

from empulse.emby.server import is_same_server


@dataclass(frozen=True)
class PlayScope:
    """The plays a query may read. Part of the key of every cached result, so it must stay hashable.

    A query puts *sql* behind a condition of its own, and *params* in the same place among the
    parameters. What someone may see needs no condition for the servers, because they see all plays
    of their users, also of one whose server is closed to them now. Which users are the same person can change any time, so it is asked for with
    every request. Another limit, such as the server someone chose, belongs in here.
    """

    user_ids: tuple[str, ...] | None = None  # all users of one person, None means everyone's
    gone_ids: tuple[str, ...] = ()  # those of them who are not in Emby, as far as known. Their plays stay
    server: int | None = None  # the number of the chosen server, None means all. Says nothing about access

    @property
    def is_everyone(self) -> bool:
        """Whether they are an admin, also one who chose a server."""
        return self.user_ids is None

    @property
    def present_ids(self) -> tuple[str, ...] | None:
        """The users who open their server to this person. None means every server."""
        return None if self.user_ids is None else tuple(i for i in self.user_ids if i not in self.gone_ids)

    @property
    def sql(self) -> str:
        users = "" if self.user_ids is None else f" AND user_id IN ({', '.join('?' * len(self.user_ids))})"
        return users + ("" if self.server is None else " AND server_id = ?")

    @property
    def params(self) -> list[str | int]:
        return [*(self.user_ids or ()), *([] if self.server is None else [self.server])]

    def may_see(self, owner_id: str | None) -> bool:
        """Whether an item, library or user is on a server where one of their users still is. The IDs tell, also
        while that server is down or disconnected. The chosen server does not matter."""
        return self.present_ids is None or any(is_same_server(owner_id or "", user_id) for user_id in self.present_ids)

    def is_own(self, user_id: str | None) -> bool:
        """Whether they may see what belongs to this user, on whatever server."""
        return self.user_ids is None or user_id in self.user_ids

    def includes(self, user_id: str | None, server: int | None) -> bool:
        return self.is_own(user_id) and self.server in (None, server)

    def narrowed_to(self, user_ids: tuple[str, ...]) -> "PlayScope":
        """Only the plays of these users. Someone limited to their own keeps those."""
        return replace(self, user_ids=user_ids) if self.is_everyone else self


EVERYONE = PlayScope()
