"""Since when nobody has used a title, and how much space it takes. See "Unused since" in GLOSSARY.md."""

import calendar
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NamedTuple
from zoneinfo import ZoneInfo

Kind = Literal["Movie", "Series"]


class Play(NamedTuple):
    """The last use of a movie, or of any episode of a series, as recorded here or known to Emby."""

    kind: Kind
    item_id: str | None
    canonical: str  # see canonical_name
    year: int | None  # None for a series, because the year of an episode is another one
    played_at: datetime | None  # None if Emby has no date
    movie_key: str | None = None


@dataclass
class StoredTitle:
    """A movie item or a series on one server."""

    item_id: str
    kind: Kind
    name: str
    canonical: str
    year: int | None
    added: datetime | None = None  # of a series: its newest episode
    files: dict[str, int | None] = field(default_factory=dict)  # sizes, None if unknown


class Storage(NamedTuple):
    """Everything on one server."""

    titles: list[StoredTitle]
    plays: list[Play]


def latest(dates: Iterable[datetime | None]) -> datetime | None:
    return max((date for date in dates if date), default=None)


@dataclass
class Size:
    known: int = 0
    has_unknown: bool = False

    def add(self, size: int | None) -> None:
        self.known += size or 0
        self.has_unknown |= size is None

    def add_all(self, other: "Size") -> None:
        self.known += other.known
        self.has_unknown |= other.has_unknown


@dataclass(eq=False)
class Title:
    """A movie or series, with everything the servers in question have of it."""

    kind: Kind
    name: str
    canonical: str
    year: int | None
    stored: list[tuple[int | None, StoredTitle]] = field(default_factory=list)  # with the number of the server
    is_played: bool = False
    last_played: datetime | None = None
    added: datetime | None = None
    sizes: dict[int | None, Size] = field(default_factory=dict)  # by number of the server
    size: Size = field(default_factory=Size)

    @property
    def item_ids(self) -> dict[int | None, str]:
        """One for each server."""
        return {number: stored.item_id for number, stored in reversed(self.stored)}

    @property
    def unused_since(self) -> datetime | None:
        """None if it was played at an unknown time, or if Emby does not know when it was added."""
        return self.last_played if self.is_played else self.added

    def note_play(self, played_at: datetime | None) -> None:
        self.is_played = True
        self.last_played = latest((self.last_played, played_at))

    def note_possible_play(self, played_at: datetime | None) -> None:
        """One that may be of another title. It never makes this one look unused for longer."""
        if self.is_played or not (played_at and self.added) or played_at > self.added:
            self.note_play(played_at)

    def sum_up_files(self) -> None:
        self.added = latest(stored.added for _, stored in self.stored)
        files: dict[int | None, dict[str, int | None]] = defaultdict(dict)
        for number, stored in self.stored:
            files[number] |= stored.files  # versions can list the files of each other
        for number, sizes in files.items():
            self.sizes[number] = Size()
            for size in sizes.values():
                self.sizes[number].add(size)
            self.size.add_all(self.sizes[number])


def combine(storage: dict[int | None, Storage], movie_keys: dict[str, str], recorded: list[Play]) -> list[Title]:
    """The titles of these servers. A play counts for all versions, also on another server.

    When in doubt, a play counts: a title that wrongly looks unused may get deleted.
    """
    titles: dict[tuple, Title] = {}
    by_id: dict[tuple[Kind, str | None], Title] = {}
    by_name: dict[tuple[Kind, str], list[Title]] = defaultdict(list)
    for number, server in storage.items():
        for item in server.titles:
            key = ("Series", item.canonical, item.year)
            if item.kind == "Movie":
                key = ("Movie", movie_keys.get(item.item_id, f"item:{item.item_id}"))
            if key not in titles:
                titles[key] = Title(item.kind, item.name, item.canonical, item.year)
                by_name[item.kind, item.canonical].append(titles[key])
            titles[key].stored.append((number, item))
            by_id[item.kind, item.item_id] = titles[key]
    for title in titles.values():
        title.sum_up_files()

    possible: list[tuple[Title, datetime | None]] = []
    # Emby knows its own IDs. A recorded one can belong to another title by now.
    for plays, is_current in ((recorded, False), *((server.plays, True) for server in storage.values())):
        for play in plays:
            with_id = by_id.get((play.kind, play.item_id))
            same_name = [
                title for title in by_name.get((play.kind, play.canonical), ())
                if not play.year or not title.year or play.year == title.year
            ]
            if is_current or not play.movie_key and play.kind == "Movie":
                certain = [with_id] if with_id else []
            elif play.kind == "Movie":
                certain = [found] if (found := titles.get(("Movie", play.movie_key))) else []
            else:  # series follow their name, see ADR 0003
                certain = [with_id] if with_id in same_name else same_name
            for title in certain:
                title.note_play(play.played_at)
            possible += [(title, play.played_at) for title in (with_id, *same_name) if title and title not in certain]
    for title, played_at in possible:
        title.note_possible_play(played_at)
    return list(titles.values())


def months_ago(months: int, tz: str) -> datetime:
    now = datetime.now(ZoneInfo(tz))
    year, month = divmod(now.year * 12 + now.month - 1 - months, 12)
    day = min(now.day, calendar.monthrange(year, month + 1)[1])
    return now.replace(year=year, month=month + 1, day=day)
