"""What takes up space on an Emby server, and what its users did with it."""

import asyncio

from empulse.cleanup import Play, Storage, StoredTitle, latest
from empulse.emby.client import EmbyClient, IncompleteAnswerError
from empulse.emby.models import EmbyStoredItem, EmbyUsedItem
from empulse.titles import canonical_name

USERS_AT_ONCE = 4


def _files(item: EmbyStoredItem) -> dict[str, int | None]:
    # By path, because an item can list the files of its other versions too, and two episodes can share one
    return {s.path or s.id or item.id: s.size or None for s in item.media_sources} or {item.id: None}


def _last_plays(used: list[EmbyUsedItem]) -> list[Play]:
    """One for each title, whoever it was."""
    plays: dict[str, Play] = {}
    for item in used:
        if item.type == "Episode":
            play = Play("Series", item.series_id, canonical_name(item.series_name), None, item.user_data.last_played)
        else:
            play = Play("Movie", item.id, canonical_name(item.name), item.production_year, item.user_data.last_played)
        key = play.item_id or item.id
        earlier = plays.get(key)
        plays[key] = play._replace(played_at=latest((play.played_at, earlier and earlier.played_at)))
    return list(plays.values())


async def load_storage(client: EmbyClient) -> Storage:
    """Every movie and series with files, and what was played. Raises if anything is missing in the answers."""
    limit = asyncio.Semaphore(USERS_AT_ONCE)

    async def used_by(user_id: str) -> list[EmbyUsedItem]:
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
    titles = {}
    for kind, items in (("Movie", movies), ("Series", series)):
        for item in items:
            titles[item.id] = StoredTitle(item.id, kind, item.name, canonical_name(item.name), item.production_year)
    for item in movies:
        titles[item.id].added = item.date_created
        titles[item.id].files = _files(item)
    for episode in episodes:
        # A virtual one is known to Emby, but there is no file
        if (title := titles.get(episode.series_id)) and episode.location_type != "Virtual":
            title.added = latest((title.added, episode.date_created))
            title.files |= _files(episode)
    return Storage(
        [title for title in titles.values() if title.files],
        _last_plays([item for task in users for item in task.result()]),
    )
