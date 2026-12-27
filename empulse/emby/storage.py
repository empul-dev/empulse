"""What takes up space on an Emby server, and what its users did with it."""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from empulse.emby.client import EmbyClient, IncompleteAnswerError
from empulse.emby.models import EmbyStoredItem
from empulse.titles import canonical_name

USERS_AT_ONCE = 4


@dataclass
class StoredTitle:
    """A movie item or a series on one server."""

    item_id: str
    item_type: str  # Movie or Series
    name: str
    canonical: str
    year: int | None
    added: datetime | None = None  # of a series: its newest episode
    files: dict[str, int | None] = field(default_factory=dict)  # sizes, None if unknown
    is_played: bool = False  # in Emby, by anyone, also if only started
    last_played: datetime | None = None  # None if Emby has no date


def latest(dates: Iterable[datetime | None]) -> datetime | None:
    return max((date for date in dates if date), default=None)


def _files(item: EmbyStoredItem) -> dict[str, int | None]:
    # By path, because an item can list the files of its other versions too, and two episodes can share one
    return {s.path or s.id or item.id: s.size or None for s in item.media_sources} or {item.id: None}


def _title(item: EmbyStoredItem, item_type: str) -> StoredTitle:
    return StoredTitle(item.id, item_type, item.name, canonical_name(item.name), item.production_year)


async def load_storage(client: EmbyClient) -> list[StoredTitle]:
    """Every movie and series with files. Raises if anything is missing in the answers."""
    limit = asyncio.Semaphore(USERS_AT_ONCE)

    async def used_by(user_id: str):
        async with limit:
            return await client.get_used_items(user_id)

    try:
        async with asyncio.TaskGroup() as group:
            loading = [group.create_task(client.get_stored_items(kind)) for kind in ("Movie", "Series", "Episode")]
            users = [group.create_task(used_by(user.id)) for user in await client.get_users()]
            if not users:  # every title would look unplayed
                raise IncompleteAnswerError("no users")
    except ExceptionGroup as errors:
        raise errors.exceptions[0] from None

    movies, series, episodes = (task.result() for task in loading)
    titles = {item.id: _title(item, "Series") for item in series}
    for item in movies:
        titles[item.id] = _title(item, "Movie")
        titles[item.id].added = item.date_created
        titles[item.id].files = _files(item)
    for episode in episodes:
        # A virtual one is known to Emby, but there is no file
        if (title := titles.get(episode.series_id)) and episode.location_type != "Virtual":
            title.added = latest((title.added, episode.date_created))
            title.files |= _files(episode)
    for item in (item for task in users for item in task.result()):
        if title := titles.get(item.series_id or item.id):
            title.is_played = True
            title.last_played = latest((title.last_played, item.user_data.last_played))
    return [title for title in titles.values() if title.files]
