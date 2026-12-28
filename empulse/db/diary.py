"""The diary: what one person watched and when. See GLOSSARY.md for diary, diary entry and finished."""

from collections.abc import Collection, Container, Iterable, Iterator
from datetime import datetime, timedelta
from typing import NamedTuple

import aiosqlite

from empulse.database import MIN_PLAY_SECONDS, NAMED_PLAYS
from empulse.db.movies import with_visible_links
from empulse.db.persons import get_person_scope
from empulse.db.series import CurrentSeries, get_current_ids
from empulse.db.users import get_all_users
from empulse.emby.models import EmbyUsedItem
from empulse.finished import Finished
from empulse.period import _local, _zone
from empulse.play_scope import EVERYONE, PlayScope


# Between start and end without playback, paused or not. More than an evening has for dinner, less than a night
BREAK = timedelta(hours=4)
# How long after a title was finished its rest can follow. Later on, playing its end means that someone skipped there
REST_FOLLOWS = timedelta(days=7)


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
    current_ids = await get_current_ids(db)
    finished_at: dict[tuple, datetime] = {}
    titles: dict[TitleKey, dict] = {}
    entries: dict[tuple[str, TitleKey], dict] = {}
    for play, title_key, part, done in _shown(await _get_plays(db, user_id, ", link_id"), running):
        begin, shown_time, time_is_end = _sitting(play, tz)
        # The credits on the next evening run to the end, but were not stopped anywhere
        before = finished_at.get((title_key, part))
        is_rest = bool(play["watched"] and before and begin - before < REST_FOLLOWS)
        if done:
            finished_at[title_key, part] = begin
        _add_to_title(titles.setdefault(title_key, {"rank": (False, False)}), play, scope, current_ids)
        day = begin.date().isoformat()
        entry = entries.setdefault((day, title_key), {
            "title_key": title_key, "day": day, "seconds": 0, "last_begin": begin, "parts": {},
        })
        entry["seconds"] += play["seconds"]
        entry["last_begin"] = max(entry["last_begin"], begin)
        shown = entry["parts"].setdefault(part, {"begin": begin, "time": shown_time, "time_is_end": time_is_end})
        if begin < shown["begin"]:
            shown.update(begin=begin, time=shown_time, time_is_end=time_is_end)
        _add_to_part(shown, play, done, was_stopped=not done and not is_rest)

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
        # The title watched last is the last one of its day
        "entries": [
            _entry(entry, positions[entry["title_key"]]) for entry in sorted(entries.values(), key=lambda e: e["last_begin"])
        ],
    }


async def get_persons_with_diary(db: aiosqlite.Connection, running: Collection[int] = ()) -> list[dict]:
    """For admins only. Everyone whose diary has an entry, by name and as in get_all_users(). *running* is that of get_diary().

    Asks only whether a single play makes an entry, so it misses someone who has never played more than a
    title shorter than 10 minutes, and that in several parts."""
    # A watched play finishes its title if it was at least half as long as that, see finished.py
    rows = await db.execute_fetchall(
        f"""SELECT DISTINCT COALESCE(person_id, user_id) FROM history
            WHERE item_type IN ('Movie', 'Episode') AND id NOT IN ({", ".join("?" * len(running))})
                AND (duration_seconds >= ? OR watched AND duration_seconds >= COALESCE(runtime_ticks, 0) / 10000000.0 / 2)""",
        [*running, MIN_PLAY_SECONDS],
    )
    with_diary = {person_id for person_id, in rows}
    return [person for person in await get_all_users(db, EVERYONE, "user", "asc") if person["emby_user_id"] in with_diary]


async def get_seen_according_to_emby(
    db: aiosqlite.Connection, scope: PlayScope, user_id: str, items: Iterable[EmbyUsedItem], running: Container[int] = ()
) -> list[dict]:
    """The titles that are not in the diary of this person, by name. *items* are what Emby has marked as played for them.

    *scope* and *running* are those of get_diary()."""
    in_diary = {title_key for _, title_key, *_ in _shown(await _get_plays(db, user_id), running)}
    movie_keys = dict(await db.execute_fetchall("SELECT item_id, movie_key FROM movie_identity WHERE current = 1"))
    found: dict[TitleKey, dict] = {}
    for item in items:
        if item.type == "Movie":
            title_key, item_id, name = TitleKey("Movie", movie_keys.get(item.id, f"item:{item.id}")), item.id, item.name
        elif item.series_name:
            title_key, item_id, name = TitleKey("Series", item.series_name), item.series_id or item.id, item.series_name
        else:
            title_key, item_id, name = TitleKey("Episode", item.id), item.id, item.name
        if title_key not in in_diary and scope.may_see(item_id):
            year = item.production_year if item.type == "Movie" else None
            found.setdefault(title_key, {"id": item_id, "name": name or "Unknown", "year": year, "type": title_key.type})
    return sorted(found.values(), key=lambda title: (title["name"].casefold(), title["year"] or 0, title["id"]))


async def _get_plays(db: aiosqlite.Connection, user_id: str, more_columns: str = "") -> list[aiosqlite.Row]:
    """All movies and episodes this person played, in the order of their start."""
    person_scope = await get_person_scope(db, user_id)
    return await db.execute_fetchall(
        f"""SELECT id, item_type, movie_key, item_id AS played_id, item_name, year, NULLIF(series_name, '') AS series_name,
                   NULLIF(series_id, '') AS series_id, season_number, episode_number, started_at, stopped_at,
                   COALESCE(duration_seconds, 0) AS seconds, watched, percent_complete,
                   COALESCE(runtime_ticks, 0) / 10000000 AS runtime{more_columns}
            FROM ({NAMED_PLAYS}) WHERE item_type IN ('Movie', 'Episode'){person_scope.sql} ORDER BY started_at, id""",
        person_scope.params,
    )


def _shown(plays: list[aiosqlite.Row], running: Container[int]) -> Iterator[tuple[aiosqlite.Row, TitleKey, object, bool]]:
    """The plays that are in the diary, each with its title, its part of it and whether it finished that."""
    finished = Finished()
    for play in plays:
        if play["id"] in running:
            continue
        title_key, part = _title_and_part(play)
        done = finished.add((title_key, part), play["seconds"], bool(play["watched"]), play["runtime"])
        if done or play["seconds"] >= MIN_PLAY_SECONDS:
            yield play, title_key, part, done


def _sitting(play: aiosqlite.Row, tz: str) -> tuple[datetime, str, bool]:
    """When the play began, in *tz*, the time to show for it, and whether that is the end instead.

    A play that was continued within a day is a single row of the history, with the first start. After a break
    it belongs to the last sitting, of which only the end is known, and that it was no longer than the whole play."""
    start, end = _local(play["started_at"], "UTC"), _local(play["stopped_at"], "UTC")
    played = timedelta(seconds=play["seconds"])
    zone = _zone(tz)
    if end and end - start - played >= BREAK:
        return (end - played).astimezone(zone), end.astimezone(zone).strftime("%H:%M"), True
    start = start.astimezone(zone)
    return start, start.strftime("%H:%M"), False


def _title_and_part(play: aiosqlite.Row) -> tuple[TitleKey, object]:
    """The title, and what identifies the episode in it if it is a series."""
    if play["item_type"] == "Movie":
        return TitleKey("Movie", play["movie_key"]), None
    if not play["series_name"]:
        return TitleKey("Episode", play["played_id"]), None
    numbers = play["season_number"], play["episode_number"]
    return TitleKey("Series", play["series_name"]), play["played_id"] if None in numbers else numbers


def _add_to_title(title: dict, play: aiosqlite.Row, scope: PlayScope, current_ids: dict[CurrentSeries, str]) -> None:
    """The name is that of the latest play. The ID too, but rather one they may open, and rather of the series than of an
    episode. *current_ids* has the IDs of series that were added to Emby again."""
    is_movie = play["item_type"] == "Movie"
    title["name"] = play["series_name"] or play["item_name"]
    title["year"] = play["year"] if is_movie else None
    series_id = current_ids.get((play["series_id"], play["series_name"]), play["series_id"])
    item_id = play["played_id"] if is_movie else series_id or play["played_id"]
    rank = scope.may_see(item_id), is_movie or play["series_id"] is not None
    if rank >= title["rank"]:
        title.update(rank=rank, id=item_id, play=dict(play))


def _add_to_part(part: dict, play: aiosqlite.Row, done: bool, was_stopped: bool) -> None:
    part.update(season=play["season_number"], number=play["episode_number"], name=play["item_name"] or "Unknown")
    part["finished"] = part.get("finished", False) or done
    part["was_stopped"] = part.get("was_stopped", True) and was_stopped
    part["percent"] = max(part.get("percent", 0), play["percent_complete"] or 0)


def _entry(entry: dict, position: int) -> dict:
    parts = [
        {
            "season": part["season"], "number": part["number"], "name": part["name"], "time": part["time"],
            "time_is_end": part["time_is_end"], "finished": part["finished"],
            "stopped_at": part["percent"] if part["was_stopped"] else None,
        }
        for part in sorted(entry["parts"].values(), key=lambda part: part["begin"])
    ]
    is_series = entry["title_key"].type == "Series"
    return {
        "title": position, "day": entry["day"], "time": parts[0]["time"],
        "time_is_end": parts[0]["time_is_end"], "seconds": entry["seconds"], "finished": any(part["finished"] for part in parts),
        "stopped_at": None if is_series else parts[0]["stopped_at"], "episodes": parts if is_series else [],
    }
