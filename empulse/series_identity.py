"""Recognise a series after it got another name in Emby.

Identifying a series again changes its name but not its IDs. Statistics group
by series name, so earlier plays have to follow to the new one.
"""

import logging
from collections.abc import Callable

import aiosqlite

from empulse.db import series as series_db
from empulse.db.series import SeriesPk
from empulse.emby.answers import gather_answers
from empulse.emby.client import EmbyClient
from empulse.identity_sync import run_hourly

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


class SeriesIdentitySync:
    """Keeps the current names of played series up to date in the background."""

    def __init__(self, clients: list[EmbyClient], db_factory: Callable[[], aiosqlite.Connection]):
        self.clients = clients
        self.get_db = db_factory
        self.is_complete = False  # whether every server answered the last sync

    async def run(self) -> None:
        await run_hourly("Series", self.sync, lambda: self.is_complete)

    async def sync(self) -> int:
        """Returns the number of old names that were added, changed or removed."""
        # Each server on its own: it knows only its own IDs, and the names of one that is down stay
        answers = await gather_answers(self._sync_server(client) for client in self.clients)
        self.is_complete = len(answers) == len(self.clients)
        return sum(answers)

    async def _sync_server(self, client: EmbyClient) -> int:
        db = self.get_db()
        plays = await series_db.get_played_episodes(db)
        known = await series_db.get_renamed(db)
        played = {(p["series_id"], p["series_name"]) for p in plays}
        series = await client.get_items_by_id(sorted({i for i, _ in played | known.keys()}), "Series")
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
        return len(changed) + len(removed)

    async def _same_series(self, client: EmbyClient, pks: set[SeriesPk], plays: list[dict]) -> set[SeriesPk]:
        """Those that Emby still has under their ID. One episode is proof for all of them."""
        candidates = [p for p in plays if (p["series_id"], p["series_name"]) in pks]
        item_ids = sorted({p["item_id"] for p in candidates if p["item_id"]})
        found = await client.get_items_by_id(item_ids, "Episode")
        episodes = {str(e["Id"]): e for e in found}
        return {
            (p["series_id"], p["series_name"]) for p in candidates if _is_same_file(p, episodes.get(p["item_id"]))
        }
