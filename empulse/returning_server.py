"""Give a server from before several were supported the prefix that further servers have.

Its recorded plays and users have IDs without one, like those of the first server. Both cannot
be connected like that, and with a new prefix alone it would start again without its history.
See docs/adr/0005-ids-carry-their-server.md.
"""

import logging
import sqlite3

from empulse.db.servers import NEXT_FURTHER_NUMBER, UNCLAIMED
from empulse.emby.server import PREFIX_FORMAT, KnownServer
from empulse.i18n import mark
from empulse.safe_write import ChangeError, SafeWriter

logger = logging.getLogger("empulse.returning_server")


class ReturningServer(SafeWriter):
    _backup_kind = "server"

    async def give_prefix(self, emby_id: str, user_ids: list[str]) -> KnownServer:
        """Change every recorded ID of this server. *user_ids* are those of its users whose server
        was not stored or guessed wrongly."""
        async with self._exclusive():
            server = await self._write_with_backup(_give_prefix, emby_id, user_ids)
            logger.info("Server %s got its earlier plays and users back with the prefix %s", server.number, server.id_prefix)
            return server


def _give_prefix(db: sqlite3.Connection, sessions: list[dict], emby_id: str, user_ids: list[str]) -> KnownServer:
    db.executemany(
        f"UPDATE users SET server_id = ? WHERE {UNCLAIMED} AND emby_user_id = ?",
        [(emby_id, user_id) for user_id in user_ids],
    )
    users = {row[0] for row in db.execute("SELECT emby_user_id FROM users WHERE server_id = ?", [emby_id])}
    if any(session.get("user_id") in users for session in sessions):
        raise ChangeError(mark("Still streaming. Try again later."))
    db.execute(
        f"""INSERT OR IGNORE INTO servers (id, emby_id, id_prefix)
           SELECT {NEXT_FURTHER_NUMBER}, ?, '' FROM servers""", [emby_id],
    )
    [number] = db.execute("SELECT id FROM servers WHERE emby_id = ?", [emby_id]).fetchone()
    prefix = PREFIX_FORMAT % number
    db.execute("UPDATE servers SET id_prefix = ? WHERE id = ?", [prefix, number])

    known = {"prefix": prefix, "number": number, "emby_id": emby_id}
    for statement in _CHANGES:
        db.execute(statement, known)
    return KnownServer(number, prefix)


def _prefixed(*columns: str) -> str:
    """Empty and missing IDs stay as they are."""
    return ", ".join(f"{c} = CASE WHEN {c} <> '' THEN :prefix || {c} ELSE {c} END" for c in columns)


_USERS = "(SELECT emby_user_id FROM users WHERE server_id = :emby_id)"
_MOVIES = "(SELECT item_id, COALESCE(item_name, ''), COALESCE(year, 0) FROM history WHERE item_type = 'Movie' AND {})"
_SERIES = "(SELECT series_id, series_name FROM history WHERE item_type = 'Episode' AND {})"
_HIDDEN = """(SELECT 'Movie', item_id, COALESCE(item_name, ''), COALESCE(year, 0) FROM history
              WHERE item_type = 'Movie' AND item_id <> '' AND {0}
              UNION SELECT 'Episode', series_id, series_name, 0 FROM history
              WHERE item_type = 'Episode' AND series_id <> '' AND series_name <> '' AND {0})"""
_ITS_PLAYS = "server_id = :number"
_OTHER_PLAYS = "server_id IS NOT :number"
_IS_PLAYED_ELSEWHERE = f"(item_type, item_id, title, year) IN {_HIDDEN.format(_OTHER_PLAYS)}"
# Of a title whose plays are deleted, only the user is left to tell the server
_ITS_HIDDEN = f"""item_id <> '' AND ((item_type, item_id, title, year) IN {_HIDDEN.format(_ITS_PLAYS)}
                  OR (user_id IN {_USERS} AND item_id NOT GLOB 's[0-9]*-*' AND NOT {_IS_PLAYED_ELSEWHERE}))"""

# In this order: the identities and hidden titles need the server and the old IDs of the plays, and the plays those of the users
_CHANGES = [
    f"UPDATE history SET server_id = :number WHERE user_id IN {_USERS}",

    # Another server can have played the same title under the same ID, so its identity is copied.
    # An ID that Emby gave the movie later could be from either server, so it links to the played one.
    f"""INSERT INTO movie_identity (item_id, title, year, movie_key, link_id, source, imdb_key, current)
        SELECT :prefix || item_id, title, year,
               CASE WHEN movie_key LIKE 'item:%' THEN 'item:' || :prefix || substr(movie_key, 6) ELSE movie_key END,
               :prefix || item_id, source, imdb_key, 0
        FROM movie_identity WHERE (item_id, title, year) IN {_MOVIES.format(_ITS_PLAYS)}""",
    f"""DELETE FROM movie_identity WHERE current = 0
        AND (item_id, title, year) IN {_MOVIES.format(_ITS_PLAYS)}
        AND (item_id, title, year) NOT IN {_MOVIES.format(f"item_id <> '' AND {_OTHER_PLAYS}")}""",
    f"""INSERT INTO series_identity (series_id, series_name, current_name)
        SELECT :prefix || series_id, series_name, current_name
        FROM series_identity WHERE (series_id, series_name) IN {_SERIES.format(_ITS_PLAYS)}""",
    f"""DELETE FROM series_identity WHERE (series_id, series_name) IN {_SERIES.format(_ITS_PLAYS)}
        AND (series_id, series_name) NOT IN {_SERIES.format(
            f"series_id <> '' AND series_name <> '' AND {_OTHER_PLAYS}")}""",
    # The IDs found for series could be from either server. The next sync finds them again
    "DELETE FROM readded_series WHERE series_id NOT GLOB 's[0-9]*-*'",

    # A title is hidden for every user of a person, so its server can be another than that of the user
    f"""INSERT OR IGNORE INTO review_hidden (user_id, item_type, item_id, title, year)
        SELECT user_id, item_type, :prefix || item_id, title, year FROM review_hidden WHERE {_ITS_HIDDEN}""",
    f"DELETE FROM review_hidden WHERE {_ITS_HIDDEN} AND NOT {_IS_PLAYED_ELSEWHERE}",

    # The main user of a person can be from this server, also for plays of the others
    f"UPDATE history SET {_prefixed('person_id')} WHERE person_id IN {_USERS}",
    f"UPDATE users SET {_prefixed('person_id')} WHERE person_id IN {_USERS}",
    f"UPDATE history SET {_prefixed('user_id', 'item_id', 'series_id')} WHERE {_ITS_PLAYS}",
    f"UPDATE review_hidden SET {_prefixed('user_id')} WHERE user_id IN {_USERS}",
    # An origin is "time|user|item", see playback_import.py
    f"""UPDATE play_origins SET user_id = :prefix || user_id,
               origin = replace(origin, '|' || user_id || '|', '|' || :prefix || user_id || '|' || :prefix)
        WHERE user_id IN {_USERS}""",
    # The signed cookie holds the old ID
    f"DELETE FROM login_sessions WHERE emby_user_id IN {_USERS}",
    """UPDATE users SET emby_user_id = :prefix || emby_user_id,
              thumb_url = CASE WHEN thumb_url IS NOT NULL THEN '/api/img/user/' || :prefix || emby_user_id END
       WHERE server_id = :emby_id""",

    # Those without a server are from before it was stored. The next sync adds the ones that still exist.
    f"UPDATE libraries SET {_prefixed('emby_library_id')} WHERE {_ITS_PLAYS}",
    "DELETE FROM libraries WHERE server_id IS NULL",
]
