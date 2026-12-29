"""The diary: what one person watched and when. See GLOSSARY.md for diary, diary entry and finished."""

import json
from collections.abc import Container, Iterable, Iterator
from datetime import datetime, timedelta
from typing import NamedTuple

import aiosqlite

from empulse.database import MIN_PLAY_SECONDS, NAMED_PLAYS
from empulse.db.cached import cached
from empulse.db.history import LONG_BREAK
from empulse.db.movies import with_visible_links
from empulse.db.persons import get_person_scope
from empulse.db.series import CurrentSeries, get_current_ids
from empulse.db.users import get_all_users
from empulse.emby.models import EmbyUsedItem
from empulse.finished import WATCHED_PERCENT, Finished
from empulse.period import _local, _zone
from empulse.i18n import t
from empulse.play_scope import EVERYONE, PlayScope


# How long after a title was finished its rest can follow. Later on, playing its end means that someone skipped there
REST_FOLLOWS = timedelta(days=7)


class TitleKey(NamedTuple):
    """What identifies a title, also when it was played under another ID."""

    type: str  # Movie, Series, or Episode for one that was played without a series
    key: str  # the movie key, the current name of the series or the item ID


class ShownPlay(NamedTuple):
    """A play that is in the diary."""

    play: aiosqlite.Row
    title_key: TitleKey
    part: object  # what identifies the episode in a series, see _title_and_part()
    done: bool  # whether it finished that


class Sitting(NamedTuple):
    """When a play is shown."""

    begin: datetime  # in the display timezone
    time: str
    time_is_end: bool  # whether the time is the end, because the begin is not known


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
        sitting = _sitting(play, tz)
        begin = sitting.begin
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
        shown = entry["parts"].setdefault(part, {"sitting": sitting})
        if begin < shown["sitting"].begin:
            shown["sitting"] = sitting
        _add_to_part(shown, play, done, was_stopped=not done and not is_rest)

    movies = [{"title_key": key, **title["play"]} for key, title in titles.items() if key.type == "Movie"]
    for movie in await with_visible_links(db, scope, movies, "link_id"):
        titles[movie["title_key"]]["id"] = movie["link_id"]
    positions = {key: position for position, key in enumerate(titles)}
    return {
        "titles": [
            {
                "id": title["id"] if scope.may_see(title["id"]) else None,
                "name": title["name"] or t("Unknown"), "year": title["year"], "type": title_key.type,
            }
            for title_key, title in titles.items()
        ],
        # The title watched last is the last one of its day
        "entries": [
            _entry(entry, positions[entry["title_key"]]) for entry in sorted(entries.values(), key=lambda e: e["last_begin"])
        ],
    }


@cached
async def get_persons_with_diary(db: aiosqlite.Connection, running: tuple[int, ...] = ()) -> list[dict]:
    """For admins only. Everyone whose diary has an entry, by name and as in get_all_users(). *running* is that of get_diary()."""
    rows = await db.execute_fetchall(
        f"""SELECT COALESCE(person_id, user_id), MAX(duration_seconds) >= ? AS has_entry FROM history
            WHERE item_type IN ('Movie', 'Episode') AND id NOT IN ({", ".join("?" * len(running))})
            GROUP BY 1 HAVING has_entry OR MAX(watched)""",
        [MIN_PLAY_SECONDS, *running],
    )
    # Few have only short plays. Whether these finished a title depends on all of them
    with_diary = {person_id for person_id, has_entry in rows
                  if has_entry or any(_shown(await _get_plays(db, person_id), running))}
    return [person for person in await get_all_users(db, EVERYONE, "user", "asc") if person["emby_user_id"] in with_diary]


async def get_seen_according_to_emby(
    db: aiosqlite.Connection, scope: PlayScope, user_id: str, items: Iterable[EmbyUsedItem], running: Container[int] = ()
) -> list[dict]:
    """The titles that are not in the diary of this person, by name. *items* are what Emby has marked as played for them.

    *scope* and *running* are those of get_diary()."""
    in_diary = {shown.title_key for shown in _shown(await _get_plays(db, user_id), running)}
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
            found.setdefault(title_key, {"id": item_id, "name": name or t("Unknown"), "year": year, "type": title_key.type})
    return sorted(found.values(), key=lambda title: (title["name"].casefold(), title["year"] or 0, title["id"]))


async def _get_plays(db: aiosqlite.Connection, user_id: str, more_columns: str = "") -> list[aiosqlite.Row]:
    """All movies and episodes this person played, in the order of their start."""
    person_scope = await get_person_scope(db, user_id)
    return await db.execute_fetchall(
        f"""SELECT id, item_type, movie_key, item_id AS played_id, item_name, year, NULLIF(series_name, '') AS series_name,
                   NULLIF(series_id, '') AS series_id, season_number, episode_number, started_at, stopped_at, pause_events,
                   COALESCE(duration_seconds, 0) AS seconds, watched, percent_complete,
                   COALESCE(runtime_ticks, 0) / 10000000 AS runtime{more_columns}
            FROM ({NAMED_PLAYS}) WHERE item_type IN ('Movie', 'Episode'){person_scope.sql} ORDER BY started_at, id""",
        person_scope.params,
    )


def _shown(plays: list[aiosqlite.Row], running: Container[int]) -> Iterator[ShownPlay]:
    finished = Finished()
    for play in plays:
        if play["id"] in running:
            continue
        title_key, part = _title_and_part(play)
        done = finished.add((title_key, part), play["seconds"], bool(play["watched"]), play["runtime"])
        if done or play["seconds"] >= MIN_PLAY_SECONDS:
            yield ShownPlay(play, title_key, part, done)


def _sitting(play: aiosqlite.Row, tz: str) -> Sitting:
    """A play that was continued within a day is a single row of the history, with the first start. After a break
    it belongs to the last sitting, of which only the end is known, and that it was no longer than the whole play."""
    start, end = _local(play["started_at"], "UTC"), _local(play["stopped_at"], "UTC")
    played = timedelta(seconds=play["seconds"])
    zone = _zone(tz)
    if end and end - start - played >= LONG_BREAK:
        end = _end_of_watching(play, end)
    if end and end - start - played >= LONG_BREAK:
        return Sitting((end - played).astimezone(zone), end.astimezone(zone).strftime("%H:%M"), True)
    start = start.astimezone(zone)
    return Sitting(start, start.strftime("%H:%M"), False)


def _end_of_watching(play: aiosqlite.Row, end: datetime) -> datetime:
    """Before a pause that lasted until *end*, or a long one after the title was watched, such as during the credits."""
    for pause in json.loads(play["pause_events"] or "[]"):
        began, ended = _local(pause["start"], "UTC"), _local(pause["end"], "UTC")
        is_watched = play["runtime"] and pause["position_ticks"] / 10_000_000 >= play["runtime"] * WATCHED_PERCENT / 100
        if ended >= end or (is_watched and ended - began >= LONG_BREAK):
            return began
    return end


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
    part.update(season=play["season_number"], number=play["episode_number"], name=play["item_name"] or t("Unknown"))
    part["finished"] = part.get("finished", False) or done
    part["was_stopped"] = part.get("was_stopped", True) and was_stopped
    part["percent"] = max(part.get("percent", 0), play["percent_complete"] or 0)


def _entry(entry: dict, position: int) -> dict:
    parts = [
        {
            "season": part["season"], "number": part["number"], "name": part["name"], "time": part["sitting"].time,
            "time_is_end": part["sitting"].time_is_end, "finished": part["finished"],
            "stopped_at": part["percent"] if part["was_stopped"] else None,
        }
        for part in sorted(entry["parts"].values(), key=lambda part: part["sitting"].begin)
    ]
    is_series = entry["title_key"].type == "Series"
    return {
        "title": position, "day": entry["day"], "time": parts[0]["time"],
        "time_is_end": parts[0]["time_is_end"], "seconds": entry["seconds"], "finished": any(part["finished"] for part in parts),
        "stopped_at": None if is_series else parts[0]["stopped_at"], "episodes": parts if is_series else [],
    }
