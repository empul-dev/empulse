"""The diary: what one person watched and when. See GLOSSARY.md for diary, diary entry and finished."""

from collections.abc import Container
from typing import NamedTuple

import aiosqlite

from empulse.database import MIN_PLAY_SECONDS, NAMED_PLAYS
from empulse.db.movies import with_visible_links
from empulse.db.persons import get_person_scope
from empulse.finished import Finished
from empulse.period import _local
from empulse.play_scope import PlayScope


class TitleKey(NamedTuple):
    """What identifies a title, also when it was played under another ID."""

    type: str  # Movie, Series, or Episode for one that was played without a series
    key: str  # the movie key, the current name of the series or the item ID


async def get_diary(
    db: aiosqlite.Connection, scope: PlayScope, user_id: str, tz: str, running: Container[int] = ()
) -> dict:
    """The diary of the person this user is, oldest entry first. An entry has the position of its title in "titles".

    *scope* is that of whoever looks at it, for the servers the titles may be from. *running* are the IDs of
    plays that have not ended, which are in the history from their start. "stopped_at" is the percentage that was
    reached, 0 if it is unknown and None if it was not stopped."""
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"""SELECT id, item_type, movie_key, link_id, item_id AS played_id, item_name, year, NULLIF(series_name, '') AS series_name,
                   NULLIF(series_id, '') AS series_id, season_number, episode_number, started_at,
                   COALESCE(duration_seconds, 0) AS seconds, watched, percent_complete,
                   COALESCE(runtime_ticks, 0) / 10000000 AS runtime
            FROM ({NAMED_PLAYS}) WHERE item_type IN ('Movie', 'Episode'){person_scope.sql} ORDER BY started_at, id""",
        person_scope.params,
    )
    finished = Finished()
    finished_before = set()
    titles: dict[TitleKey, dict] = {}
    entries: dict[tuple[str, TitleKey], dict] = {}
    for play in await cursor.fetchall():
        if play["id"] in running:
            continue
        title_key, part = _title_and_part(play)
        done = finished.add((title_key, part), play["seconds"], bool(play["watched"]), play["runtime"])
        # The credits on the next evening run to the end, but were not stopped anywhere
        is_rest = not done and play["watched"] and (title_key, part) in finished_before
        if done:
            finished_before.add((title_key, part))
        if not done and play["seconds"] < MIN_PLAY_SECONDS:
            continue
        _add_to_title(titles.setdefault(title_key, {"rank": (False, False)}), play, scope)
        start = _local(play["started_at"], tz)
        day, time = start.date().isoformat(), start.strftime("%H:%M")
        # To the end, because the title watched last is the last one of its day
        entry = entries.pop((day, title_key), None) or {"title_key": title_key, "day": day, "seconds": 0, "parts": {}}
        entries[day, title_key] = entry
        entry["seconds"] += play["seconds"]
        _add_to_part(entry["parts"].setdefault(part, {"time": time}), play, done, done or is_rest)

    movies = [{"title_key": key, **title["play"]} for key, title in titles.items() if key.type == "Movie"]
    for movie in await with_visible_links(db, scope, movies, "link_id"):
        titles[movie["title_key"]]["id"] = movie["link_id"]
    positions = {key: position for position, key in enumerate(titles)}
    return {
        "titles": [
            {
                "id": title["id"] if scope.may_see(title["id"]) else None,
                "name": title["name"] or "Unknown", "year": title["year"], "type": title_key.type,
            }
            for title_key, title in titles.items()
        ],
        "entries": [_entry(entry, positions[entry["title_key"]]) for entry in entries.values()],
    }


def _title_and_part(play: aiosqlite.Row) -> tuple[TitleKey, object]:
    """The title, and what identifies the episode in it if it is a series."""
    if play["item_type"] == "Movie":
        return TitleKey("Movie", play["movie_key"]), None
    if not play["series_name"]:
        return TitleKey("Episode", play["played_id"]), None
    numbers = play["season_number"], play["episode_number"]
    return TitleKey("Series", play["series_name"]), play["played_id"] if None in numbers else numbers


def _add_to_title(title: dict, play: aiosqlite.Row, scope: PlayScope) -> None:
    """The name is that of the latest play. The ID too, but rather one they may open, and rather of the series than of an episode."""
    is_movie = play["item_type"] == "Movie"
    title["name"] = play["series_name"] or play["item_name"]
    title["year"] = play["year"] if is_movie else None
    item_id = play["played_id"] if is_movie else play["series_id"] or play["played_id"]
    rank = scope.may_see(item_id), is_movie or play["series_id"] is not None
    if rank >= title["rank"]:
        title.update(rank=rank, id=item_id, play=dict(play))


def _add_to_part(part: dict, play: aiosqlite.Row, done: bool, ended: bool) -> None:
    part.update(season=play["season_number"], number=play["episode_number"], name=play["item_name"] or "Unknown")
    part["finished"] = part.get("finished", False) or done
    part["ended"] = part.get("ended", False) or ended
    part["percent"] = max(part.get("percent", 0), play["percent_complete"] or 0)


def _entry(entry: dict, position: int) -> dict:
    parts = [
        {
            "season": part["season"], "number": part["number"], "name": part["name"], "time": part["time"],
            "finished": part["finished"], "stopped_at": None if part["ended"] else part["percent"],
        }
        for part in entry["parts"].values()
    ]
    is_series = entry["title_key"].type == "Series"
    return {
        "title": position, "day": entry["day"], "time": parts[0]["time"], "seconds": entry["seconds"],
        "finished": any(part["finished"] for part in parts),
        "stopped_at": None if is_series else parts[0]["stopped_at"], "episodes": parts if is_series else [],
    }
