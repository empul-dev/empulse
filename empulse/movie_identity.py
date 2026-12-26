"""Recognise the same movie behind different Emby item IDs.

Emby gives every version (4K, 1080p) its own ID, and a new one when a file is
imported again. Statistics group by the movie key found here instead.
"""

import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace


from empulse.db import movies as movies_db
from empulse.db.movies import MovieIdentity
from empulse.emby.client import EmbyClient
from empulse.emby.server import is_same_server
from empulse.identity_sync import IdentitySync

logger = logging.getLogger("empulse.movie_identity")

_MINUTE = 60 * 10_000_000


def _provider_key(item: dict, provider: str) -> str:
    """Emby capitalises provider names inconsistently (Tmdb, TMDB, tmdb)."""
    for name, value in (item.get("ProviderIds") or {}).items():
        if name.lower() == provider:
            value = str(value or "").strip().lower()
            return f"{provider}:{value}" if value not in ("", "0") else ""
    return ""


def _normal(title: str | None) -> str:
    return (title or "").strip().casefold()


def _same_title(title: str | None, year: int | None, other_title: str | None, other_year: int | None) -> bool:
    """Same title, and the same year unless one is unknown."""
    return _normal(title) == _normal(other_title) != "" and (year == other_year or not year or not other_year)


def _is_same_movie(played: dict, item: dict) -> bool:
    """Whether an ID still means what was played under it.

    Another Emby server gives the same IDs to other movies. The exact runtime
    identifies the file even if its title and year were corrected, unless it is
    whole minutes and so probably comes from metadata.
    """
    title, year, runtime = item.get("Name"), item.get("ProductionYear"), item.get("RunTimeTicks")
    if _same_title(played["item_name"], played["year"], title, year):
        return True
    if not runtime or runtime != played["runtime_ticks"]:
        return False
    return (
        runtime % _MINUTE != 0
        or _normal(played["item_name"]) == _normal(title) != ""
        or (bool(year) and played["year"] == year)
    )


def _as_item(row: MovieIdentity) -> dict:
    """What Emby had when *row* was stored, as far as it is known."""
    keys = [key.partition(":") for key in (row.movie_key, row.imdb_key)]
    return {
        "Id": row.item_id, "Name": row.title, "ProductionYear": row.year or None,
        "ProviderIds": {provider: value for provider, _, value in keys if provider in ("tmdb", "imdb")},
    }


def resolve_identities(
    played: list[dict], library: list[dict], known: dict[tuple[str, str, int], MovieIdentity],
    is_gone: Callable[[str], bool],
) -> list[MovieIdentity]:
    """All identities, given everything Emby has right now and what was stored before.

    *is_gone* tells whether an ID that is not in *library* no longer exists. Otherwise its server
    could not be asked, and it counts as what it was: it keeps its match, but gets no new one by
    title. Only links prefer what is in *library*.

    Provider IDs seen once are remembered, because the version that had them may
    be deleted, and so is that two movies were played under one ID. Everything
    else is decided anew each time, so a match ends when the evidence for it does.
    """
    items = {str(item["Id"]): item for item in library}
    away = {i: _as_item(row) for (i, _, _), row in known.items() if row.current and i not in items and not is_gone(i)}
    items |= away
    pks = {i: (i, m.get("Name") or "", m.get("ProductionYear") or 0) for i, m in items.items()}
    remembered = [
        row for row in known.values()
        if row.source in ("emby", "file") and (row.item_id in away or not row.movie_key.startswith("item:"))
    ]
    remembered_by_id = defaultdict(list)
    for row in remembered:
        remembered_by_id[row.item_id].append(row)

    provider_keys = {}
    for item_id, item in items.items():
        tmdb, imdb = _provider_key(item, "tmdb"), _provider_key(item, "imdb")
        _, title, year = pks[item_id]
        for old in remembered_by_id[item_id]:
            # Emby can lack some of them for a while, for example during a metadata refresh
            if (
                _same_title(old.title, old.year, title, year)
                and tmdb in ("", old.movie_key)
                and imdb in ("", old.imdb_key)
            ):
                tmdb = old.movie_key if old.movie_key.startswith("tmdb:") else tmdb
                imdb = old.imdb_key
                break
        provider_keys[item_id] = tmdb, imdb
    current = set(pks.values())
    remembered = [row for row in remembered if row.pk not in current]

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
    away_by_key = defaultdict(list)
    for item_id, (tmdb, imdb) in provider_keys.items():
        pk = pks[item_id]
        key = tmdb or unify(imdb) or f"item:{item_id}"
        (away_by_key if item_id in away else ids_by_key)[key].append(item_id)
        found[pk] = MovieIdentity(*pk, key, item_id, "emby", imdb, current=True)

    keys_by_title = defaultdict(set)
    for row in found.values():
        if row.source == "emby" and row.title and row.year:
            keys_by_title[_normal(row.title), row.year].add(row.movie_key)

    def stand_alone(pk: tuple[str, str, int]) -> MovieIdentity:
        return MovieIdentity(*pk, f"item:{pk[0]}:{pk[1]}:{pk[2]}", pk[0], "none")

    def follow(pk: tuple[str, str, int]) -> MovieIdentity | None:
        """What was stored for a play whose server is away, unless it leads to another movie now."""
        old = known.get(pk)
        if not old or old.source != "title" or not old.movie_key.startswith("item:"):
            return old and replace(old, movie_key=unify(old.movie_key))
        # Without a provider ID, the match is with an ID, which can belong to another movie by now
        match_id = old.movie_key.removeprefix("item:")
        match = items.get(match_id)
        if not match:
            return old
        is_same = _same_title(pk[1], pk[2], match.get("Name"), match.get("ProductionYear"))
        return replace(old, movie_key=found[pks[match_id]].movie_key) if is_same else None

    for play in played:
        item_id = play["item_id"]
        pk = (item_id, play["item_name"] or "", play["year"] or 0)
        item = items.get(item_id)
        if item and _is_same_movie(play, item):
            now = found[pks[item_id]]
            if pk != now.pk:
                # The title it was played under may be another movie's, so it is no evidence
                found[pk] = replace(now, title=pk[1], year=pk[2], source="file", current=False)
        elif pk not in found:
            keys = keys_by_title.get((_normal(pk[1]), pk[2]), ())
            if item_id in away or (not item and not is_gone(item_id)):
                # Its server will tell. Until then, it gets no new match
                if row := follow(pk):
                    found[pk] = row
                elif item:
                    found[pk] = stand_alone(pk)
            elif len(keys) == 1:
                found[pk] = MovieIdentity(*pk, next(iter(keys)), item_id, "title")
            elif item or (pk in known and known[pk].source == "none"):
                # Must not be added to the other movie that has or had this ID
                found[pk] = stand_alone(pk)

    def link(row: MovieIdentity) -> MovieIdentity:
        ids = ids_by_key.get(row.movie_key) or away_by_key.get(row.movie_key)
        if not ids or (row.current and row.item_id in ids):
            return row
        ids = [i for i in ids if is_same_server(i, row.item_id)] or ids
        old = known.get(row.pk)
        return replace(row, link_id=old.link_id if old and old.link_id in ids else ids[-1])

    return [link(row) for row in found.values()]


class MovieIdentitySync(IdentitySync):
    """Keeps the identities up to date in the background.

    Separate from the poller: reading a large library must not delay a poll.
    """

    name = "Movie"

    async def _load_library(self, client: EmbyClient) -> tuple[EmbyClient, list[dict]]:
        library = await client.get_all_movies()
        if library:
            listed = {str(item["Id"]) for item in library}
            played = await movies_db.get_played_movies(self.get_db())
            # The listing can leave out alternate versions that still exist
            missing = sorted(i for i in {p["item_id"] for p in played} - listed if client.owns(i))
            library += await client.get_movies_by_id(missing)
        return client, library

    async def sync(self) -> int:
        db = self.get_db()
        answers = await self.ask_servers(self._load_library)
        # Without any movie, a server has no movie library or is still starting
        answered = [client for client, library in answers if library]
        self.is_complete = self.is_complete and len(answered) == len(answers)
        if not answered:
            return 0
        library = [item for _, items in answers for item in items]

        def is_gone(item_id: str) -> bool:
            return any(client.owns(item_id) and not client.may_be_copy() for client in answered)

        # Not before, because a server that returns can change the IDs of its plays, see returning_server.py
        played = await movies_db.get_played_movies(db)
        known = await movies_db.get_identities(db)
        identities = {row.pk: row for row in resolve_identities(played, library, known, is_gone)}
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
