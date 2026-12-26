"""Whose plays a page, chart or export may read."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class PlayScope:
    """The plays a query may read. Part of the key of every cached result, so it must stay hashable.

    A query puts *sql* behind a condition of its own, and *params* in the same place among the
    parameters. Another limit, such as the servers someone may see, belongs in here.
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

    def includes(self, user_id: str | None) -> bool:
        return self.is_everyone or user_id == self.user_id

    def narrowed_to(self, user_id: str) -> "PlayScope":
        """Only the plays of this user, if given. Someone limited to their own keeps those."""
        return replace(self, user_id=user_id) if user_id and self.is_everyone else self


EVERYONE = PlayScope()
