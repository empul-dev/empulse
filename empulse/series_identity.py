"""Recognise a series after it got another name or another ID in Emby.

Identifying a series again changes its name but not its IDs. Statistics group
by series name, so earlier plays have to follow to the new one. A series that
was removed and added again has a new ID, which its poster and page need.
"""

import logging
from collections import defaultdict
from typing import NamedTuple

from empulse.db import series as series_db
from empulse.db.series import SeriesPk
from empulse.emby.client import EmbyClient
from empulse.identity_sync import IdentitySync

logger = logging.getLogger("empulse.series_identity")

_MINUTE = 60 * 10_000_000


def _is_same_file(play: dict, episode: dict | None) -> bool:
    """Whether Emby still has the file that was played, in the same series.

    Another Emby server gives the same IDs to other episodes. The exact runtime
    identifies the file, unless it is whole minutes and so probably comes from
    metadata.
    """
    if not episode or str(episode.get("SeriesId")) != play["series_id"]:
        return False
    runtime = episode.get("RunTimeTicks")
    if not runtime or runtime != play["runtime_ticks"]:
        return False
    title = (episode.get("Name") or "").strip().casefold()
    return runtime % _MINUTE != 0 or title == (play["item_name"] or "").strip().casefold() != ""


class _Answer(NamedTuple):
    """What a server said about the series that were played."""

    client: EmbyClient
    renamed: int
    gone: set[str]  # the IDs it was asked for and lacks
    ids_by_name: dict[str, list[str]]  # of all its series, only loaded if any is gone


class SeriesIdentitySync(IdentitySync):
    """Keeps the current names and IDs of played series up to date in the background."""

    name = "Series"

    async def sync(self) -> int:
        # Each server on its own: it knows only its own IDs, and what is known of one that is down stays
        answers = await self.ask_servers(self._ask_server)
        # Only now it is known whether a server could be the copy of another one
        return sum(answer.renamed for answer in answers) + await self._sync_ids(answers)

    async def _sync_ids(self, answers: list[_Answer]) -> int:
        db = self.get_db()
        # Not before, because a server that returns can change the IDs of its plays, see returning_server.py
        names = await series_db.get_renamed(db)
        played = {(i, names.get((i, name), name)) for i, name in await series_db.get_played_series(db)}
        known = await series_db.get_current_ids(db)
        current_ids = {pk: current_id for pk, current_id in known.items() if pk in played}
        for client, _, gone, ids_by_name in answers:
            if gone and not ids_by_name:
                self.is_complete = False  # without any series, it is probably still starting
            elif not client.may_be_copy():
                for pk in played:
                    if client.owns(pk[0]):
                        current_ids.pop(pk, None)
                        # A wrong poster is worse than none, so two of the same name are no match
                        if pk[0] in gone and len(ids := ids_by_name.get(pk[1], ())) == 1:
                            current_ids[pk] = ids[0]
        changed = {pk: current_id for pk, current_id in current_ids.items() if known.get(pk) != current_id}
        removed = [pk for pk in known if pk not in current_ids]
        if changed or removed:
            await series_db.update_current_ids(db, changed, removed)
            logger.info("Series that were added again: %d updated, %d removed", len(changed), len(removed))
        return len(changed) + len(removed)

    async def _ask_server(self, client: EmbyClient) -> _Answer:
        """Also updates the names, which need no other server."""
        db = self.get_db()
        plays = await series_db.get_played_episodes(db)
        known = await series_db.get_renamed(db)
        played = {(p["series_id"], p["series_name"]) for p in plays}
        asked = sorted({i for i, _ in played | known.keys()})
        series = await client.get_items_by_id(asked, "Series")
        names = {str(s["Id"]): s["Name"] for s in series if s.get("Name")}

        # A known name stays when Emby lacks the series or the evidence is gone
        outdated = {
            pk for pk in played | known.keys()
            if pk[0] in names and names[pk[0]] not in (pk[1], known.get(pk))
        }
        same = await self._same_series(client, outdated, plays)
        changed: dict[SeriesPk, str] = {}
        for series_id, name in outdated:
            pk = series_id, name
            # Renamed twice: the first name follows the second, even without files of its own
            if pk in same or (pk in known and (series_id, known[pk]) in same):
                changed[pk] = names[series_id]
        removed = [pk for pk in known if names.get(pk[0]) == pk[1]]

        if changed or removed:
            await series_db.update_renamed(db, changed, removed)
            logger.info("Series names: %d updated, %d removed", len(changed), len(removed))

        gone = {i for i in asked if client.owns(i)} - {str(s["Id"]) for s in series}
        ids_by_name = defaultdict(list)
        for item in await client.get_stored_items("Series") if gone else []:
            ids_by_name[item.name].append(item.id)
        return _Answer(client, len(changed) + len(removed), gone, ids_by_name)

    async def _same_series(self, client: EmbyClient, pks: set[SeriesPk], plays: list[dict]) -> set[SeriesPk]:
        """Those that Emby still has under their ID. One episode is proof for all of them."""
        candidates = [p for p in plays if (p["series_id"], p["series_name"]) in pks]
        item_ids = sorted({p["item_id"] for p in candidates if p["item_id"]})
        found = await client.get_items_by_id(item_ids, "Episode")
        episodes = {str(e["Id"]): e for e in found}
        return {
            (p["series_id"], p["series_name"]) for p in candidates if _is_same_file(p, episodes.get(p["item_id"]))
        }
