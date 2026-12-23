"""Recognise the same movie behind different Emby item IDs.

Emby gives every version (4K, 1080p) its own ID, and a new one when a file is
imported again. Statistics group by the movie key found here instead.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable

import aiosqlite

from empulse.db import movies as movies_db

logger = logging.getLogger("empulse.movie_identity")

SYNC_INTERVAL = 3600
RETRY_INTERVAL = 300
_RUNTIME_TOLERANCE_TICKS = 60 * 10_000_000


def _provider_id(item: dict, provider: str) -> str:
    """Emby capitalises provider names inconsistently (Tmdb, TMDB, tmdb)."""
    for name, value in (item.get("ProviderIds") or {}).items():
        if name.lower() == provider:
            value = str(value or "").strip().lower()
            return "" if value == "0" else value
    return ""


def _title(name: str | None, year: int | None) -> tuple[str, int] | None:
    name = (name or "").strip().casefold()
    return (name, year) if name and year else None


def _is_same_movie(played: dict, item: dict) -> bool:
    """Whether an ID still means what was played.

    Another Emby server reuses the same IDs for other movies. A renamed movie
    keeps its file, and with it year and runtime.
    """
    if (played["item_name"] or "").strip().casefold() == (item.get("Name") or "").strip().casefold():
        return True
    runtimes = played["runtime_ticks"] or 0, item.get("RunTimeTicks") or 0
    return (
        played["year"] is not None
        and played["year"] == item.get("ProductionYear")
        and all(runtimes)
        and abs(runtimes[0] - runtimes[1]) <= _RUNTIME_TOLERANCE_TICKS
    )


def resolve_identities(
    played: list[dict], library: list[dict], known: dict[str, dict]
) -> list[dict]:
    """New or changed identities, given everything Emby has right now.

    An ID that Emby has is identified by its provider IDs. One that is gone keeps
    what was known, or else needs exactly one movie with its title and year.
    Without that evidence it stays on its own.
    """
    items = {str(item["Id"]): item for item in library}

    # One version may only carry an IMDb ID while another carries both
    tmdb_by_imdb = defaultdict(set)
    for item in items.values():
        tmdb, imdb = _provider_id(item, "tmdb"), _provider_id(item, "imdb")
        if tmdb and imdb:
            tmdb_by_imdb[f"imdb:{imdb}"].add(f"tmdb:{tmdb}")

    def unify(key: str) -> str:
        matches = tmdb_by_imdb.get(key, ())
        return next(iter(matches)) if len(matches) == 1 else key

    ids_by_key = defaultdict(list)
    keys_by_title = defaultdict(set)
    found = {}
    for item_id, item in items.items():
        if tmdb := _provider_id(item, "tmdb"):
            key = f"tmdb:{tmdb}"
        elif imdb := _provider_id(item, "imdb"):
            key = unify(f"imdb:{imdb}")
        else:
            key = f"item:{item_id}"
        ids_by_key[key].append(item_id)
        if title := _title(item.get("Name"), item.get("ProductionYear")):
            keys_by_title[title].add(key)
        found[item_id] = {"item_id": item_id, "movie_key": key, "link_id": item_id, "source": "emby"}

    for play in played:
        item_id = play["item_id"]
        if item_id in items:
            if not _is_same_movie(play, items[item_id]):
                del found[item_id]
            continue
        old = known.get(item_id)
        if old and old["source"] == "emby" and not old["movie_key"].startswith("item:"):
            key, source = unify(old["movie_key"]), "emby"
        else:
            keys = keys_by_title.get(_title(play["item_name"], play["year"]), ())
            if len(keys) != 1:
                continue
            key, source = next(iter(keys)), "title"
        current = ids_by_key.get(key)
        if not current:
            continue
        link_id = old["link_id"] if old and old["link_id"] in current else current[-1]
        found[item_id] = {"item_id": item_id, "movie_key": key, "link_id": link_id, "source": source}

    return [identity for item_id, identity in found.items() if known.get(item_id) != identity]


class MovieIdentitySync:
    """Keeps the identities up to date in the background.

    Separate from the poller: reading a large library must not delay a poll.
    """

    def __init__(self, emby_client, db_factory: Callable[[], aiosqlite.Connection]):
        self.emby_client = emby_client
        self.get_db = db_factory

    async def run(self) -> None:
        while True:
            try:
                await self.sync()
                delay = SYNC_INTERVAL
            except Exception as e:
                logger.warning("Movie identity sync failed, nothing changed: %s", type(e).__name__)
                delay = RETRY_INTERVAL
            await asyncio.sleep(delay)

    async def sync(self) -> int:
        """Returns the number of new or changed identities."""
        db = self.get_db()
        library = await self.emby_client.get_all_movies()
        if not library:
            return 0  # no movie library, or Emby is still starting
        played = await movies_db.get_played_movies(db)
        listed = {str(item["Id"]) for item in library}
        # The listing can leave out alternate versions that still exist
        missing = [p["item_id"] for p in played if p["item_id"] not in listed]
        library += await self.emby_client.get_movies_by_id(missing)

        changed = resolve_identities(played, library, await movies_db.get_identities(db))
        if changed:
            await movies_db.save_identities(db, changed)
            logger.info("Movie identities updated: %d of %d movies", len(changed), len(library))
        return len(changed)
