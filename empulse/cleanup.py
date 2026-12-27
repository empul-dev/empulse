"""Since when nobody has used a title, and how much space it takes. See "Unused since" in GLOSSARY.md."""

import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from empulse.emby.storage import StoredTitle, latest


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


@dataclass
class Title:
    """A movie or series, with everything the servers in question have of it."""

    item_type: str
    name: str
    canonical: str
    year: int | None
    stored: list[tuple[int | None, StoredTitle]] = field(default_factory=list)  # with the number of the server
    is_played: bool = False
    last_played: datetime | None = None
    added: datetime | None = None
    sizes: dict[int | None, Size] = field(default_factory=dict)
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

    def finish(self) -> None:
        self.added = latest(stored.added for _, stored in self.stored)
        files: dict[int | None, dict[str, int | None]] = defaultdict(dict)
        for number, stored in self.stored:
            files[number] |= stored.files  # versions can list the files of each other
            if stored.is_played:
                self.note_play(stored.last_played)
        for number, sizes in files.items():
            self.sizes[number] = Size()
            for size in sizes.values():
                self.sizes[number].add(size)
            self.size.add_all(self.sizes[number])


def _parse(played_at: str) -> datetime:
    date = datetime.fromisoformat(played_at)
    return date if date.tzinfo else date.replace(tzinfo=timezone.utc)


def combine(storage: dict[int | None, list[StoredTitle]], movie_keys: dict[str, str], plays: list[dict]) -> list[Title]:
    """The titles of these servers. A play counts for all versions, also on another server.

    When in doubt, a play counts: a title that wrongly looks unused may get deleted.
    """
    titles: dict[tuple, Title] = {}
    by_id: dict[tuple[str, str], Title] = {}
    by_name: dict[tuple[str, str], list[Title]] = defaultdict(list)
    for number, items in storage.items():
        for item in items:
            key = ("Series", item.canonical, item.year)
            if item.item_type == "Movie":
                key = ("Movie", movie_keys.get(item.item_id, f"item:{item.item_id}"))
            if key not in titles:
                titles[key] = Title(item.item_type, item.name, item.canonical, item.year)
                by_name[item.item_type, item.canonical].append(titles[key])
            titles[key].stored.append((number, item))
            by_id[item.item_type, item.item_id] = titles[key]
    for title in titles.values():
        title.finish()

    for play in plays:
        kind, year = play["item_type"], play["year"]
        played_at = _parse(play["played_at"])
        played = titles.get((kind, play["movie_key"]))
        if not played and not play["movie_key"]:
            played = by_id.get((kind, play["item_id"]))
        if played:
            played.note_play(played_at)
        if not played or kind == "Series":  # series follow their name, see ADR 0003
            for title in by_name.get((kind, play["canonical"]), ()):
                if not year or not title.year or year == title.year:
                    title.note_play(played_at)
    return list(titles.values())


def months_ago(months: int, tz: str) -> datetime:
    now = datetime.now(ZoneInfo(tz))
    year, month = divmod(now.year * 12 + now.month - 1 - months, 12)
    day = min(now.day, calendar.monthrange(year, month + 1)[1])
    return now.replace(year=year, month=month + 1, day=day)
