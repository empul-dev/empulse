"""Recognise the same movie behind different Emby item IDs.

Emby gives every version (4K, 1080p) its own ID, and a new one when a file is
imported again. Statistics group by the movie key found here instead.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace

import aiosqlite

from empulse.db import movies as movies_db
from empulse.db.movies import MovieIdentity
from empulse.emby.client import EmbyClient

logger = logging.getLogger("empulse.movie_identity")

SYNC_INTERVAL = 3600
RETRY_INTERVAL = 300
_SECOND = 10_000_000


def _provider_key(item: dict, provider: str) -> str:
    """Emby capitalises provider names inconsistently (Tmdb, TMDB, tmdb)."""
    for name, value in (item.get("ProviderIds") or {}).items():
        if name.lower() == provider:
            value = str(value or "").strip().lower()
            return f"{provider}:{value}" if value not in ("", "0") else ""
    return ""


def _normal(title: str | None) -> str:
    return (title or "").strip().casefold()


def _is_same_movie(played: dict, item: dict) -> bool:
    """Whether an ID still means what was played under it.

    Another Emby server gives the same IDs to other movies. Within one server
    the title or year can be corrected, or the file replaced, but not all at once.
    """
    title = _normal(played["item_name"]) == _normal(item.get("Name")) != ""
    years = played["year"], item.get("ProductionYear")
    runtimes = played["runtime_ticks"] or 0, item.get("RunTimeTicks") or 0
    if all(runtimes) and abs(runtimes[0] - runtimes[1]) < _SECOND:  # the same file
        return title or (years[0] == years[1] and bool(years[0]))
    return title and (years[0] == years[1] or not all(years))


def resolve_identities(
    played: list[dict], library: list[dict], known: dict[tuple[str, str, int], MovieIdentity]
) -> list[MovieIdentity]:
    """All identities, given everything Emby has right now and what was stored before.

    Provider IDs seen once are remembered, because the version that had them may
    be deleted. Everything else is decided anew each time, so a match ends when
    the evidence for it does.
    """
    items = {str(item["Id"]): item for item in library}
    provider_keys = {i: (_provider_key(m, "tmdb"), _provider_key(m, "imdb")) for i, m in items.items()}
    pks = {i: (i, m.get("Name") or "", m.get("ProductionYear") or 0) for i, m in items.items()}

    identified_now = {pks[i] for i, keys in provider_keys.items() if any(keys)}
    remembered = [
        row for row in known.values()
        if row.source == "emby" and not row.movie_key.startswith("item:") and row.pk not in identified_now
    ]

    # One version may only carry an IMDb ID while another carries both
    tmdb_by_imdb = defaultdict(set)
    for tmdb, imdb in [*provider_keys.values(), *((r.movie_key, r.imdb_key) for r in remembered)]:
        if tmdb.startswith("tmdb:") and imdb:
            tmdb_by_imdb[imdb].add(tmdb)

    def unify(key: str) -> str:
        matches = tmdb_by_imdb.get(key, ())
        return next(iter(matches)) if len(matches) == 1 else key

    found = {row.pk: replace(row, movie_key=unify(row.movie_key), current=False) for row in remembered}
    ids_by_key = defaultdict(list)
    for item_id, (tmdb, imdb) in provider_keys.items():
        pk = pks[item_id]
        if tmdb or imdb:
            key = tmdb or unify(imdb)
        elif pk in found:  # Emby lost the provider IDs, for example during a metadata refresh
            key, imdb = found[pk].movie_key, found[pk].imdb_key
        else:
            key = f"item:{item_id}"
        ids_by_key[key].append(item_id)
        found[pk] = MovieIdentity(*pk, key, item_id, "emby", imdb, current=True)

    keys_by_title = defaultdict(set)
    for row in found.values():
        if row.title and row.year:
            keys_by_title[_normal(row.title), row.year].add(row.movie_key)

    for play in played:
        item_id = play["item_id"]
        pk = (item_id, play["item_name"] or "", play["year"] or 0)
        item = items.get(item_id)
        if item and _is_same_movie(play, item):
            now = found[pks[item_id]]
            found[pk] = replace(now, title=pk[1], year=pk[2], current=pk == now.pk)
        elif pk not in found:
            keys = keys_by_title.get((_normal(pk[1]), pk[2]), ())
            if len(keys) == 1:
                found[pk] = MovieIdentity(*pk, next(iter(keys)), item_id, "title")
            elif item:  # must not be added to the movie that has this ID now
                found[pk] = MovieIdentity(*pk, f"item:{item_id}:{pk[1]}:{pk[2]}", item_id, "none")

    def link(row: MovieIdentity) -> MovieIdentity:
        ids = ids_by_key.get(row.movie_key)
        if row.current or not ids:
            return row
        old = known.get(row.pk)
        return replace(row, link_id=old.link_id if old and old.link_id in ids else ids[-1])

    return [link(row) for row in found.values()]


class MovieIdentitySync:
    """Keeps the identities up to date in the background.

    Separate from the poller: reading a large library must not delay a poll.
    """

    def __init__(self, emby_client: EmbyClient, db_factory: Callable[[], aiosqlite.Connection]):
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
        """Returns the number of identities that were added, changed or removed."""
        db = self.get_db()
        library = await self.emby_client.get_all_movies()
        if not library:
            return 0  # no movie library, or Emby is still starting
        played = await movies_db.get_played_movies(db)
        listed = {str(item["Id"]) for item in library}
        # The listing can leave out alternate versions that still exist
        missing = sorted({p["item_id"] for p in played} - listed)
        library += await self.emby_client.get_movies_by_id(missing)

        known = await movies_db.get_identities(db)
        identities = {row.pk: row for row in resolve_identities(played, library, known)}
        changed = [row for pk, row in identities.items() if known.get(pk) != row]
        removed = [pk for pk in known if pk not in identities]
        if changed or removed:
            await movies_db.update_identities(db, changed, removed)
            logger.info(
                "Movie identities: %d updated, %d removed; Emby has %d versions of %d movies",
                len(changed), len(removed), len(library),
                len({row.movie_key for row in identities.values() if row.current}),
            )
        return len(changed) + len(removed)
