import json
from dataclasses import dataclass
from datetime import timedelta

import aiosqlite

from empulse.database import MIN_PLAY_SECONDS
from empulse.db.cached import cached
from empulse.db.persons import get_person_scope
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.stream_kind import IS_TRANSCODE_SQL, NO_REASON, REASONS_SQL, cost_sql, stream_kind as kind_of

# Playback of the same item by the same user is one play while the breaks are shorter
SAME_PLAY = timedelta(hours=24)
# Without playback, paused or not. More than an evening has for dinner, less than a night
LONG_BREAK = timedelta(hours=4)
# Neither Empulse nor Playback Reporting is older. An earlier date comes from a clock that was wrong.
FIRST_YEAR = 2018
# Condition for the plays Empulse recorded itself, at a possible time. They set the import boundary.
OWN_PLAY = f"started_at >= '{FIRST_YEAR}' AND id NOT IN (SELECT history_id FROM play_origins)"


TRANSCODING_COLUMNS = ("transcode_video_codec", "transcode_audio_codec", "video_decision", "audio_decision", "stream_info")
STREAM_COLUMNS = ("play_method", *TRANSCODING_COLUMNS)
HISTORY_COLUMNS = frozenset({
    *STREAM_COLUMNS,
    "session_key", "user_id", "user_name", "client", "device_name",
    "ip_address", "item_id", "item_name", "item_type", "series_name",
    "series_id", "season_number", "episode_number", "year",
    "runtime_ticks", "progress_ticks",
    "started_at", "stopped_at", "duration_seconds", "paused_seconds",
    "pause_events", "percent_complete", "watched", "server_id",
})


def insert_sql(data: dict) -> tuple[str, dict]:
    """Statement and parameters for a new play, which also counts for the person its user is linked to."""
    record = {"user_id": None, "stream_kind": kind_of(data)} | {k: v for k, v in data.items() if k in HISTORY_COLUMNS}
    return (
        f"INSERT INTO history ({', '.join(record)}, person_id) VALUES ({', '.join(f':{c}' for c in record)}, "
        "(SELECT person_id FROM users WHERE emby_user_id = :user_id))",
        record,
    )


async def insert_history(db: aiosqlite.Connection, data: dict):
    await insert_history_returning_id(db, data)


async def insert_history_returning_id(db: aiosqlite.Connection, data: dict) -> int:
    """Insert a history record and return its row ID."""
    cursor = await db.execute(*insert_sql(data))
    await db.commit()
    return cursor.lastrowid


_PROGRESS = ", ".join([
    *(f"{column} = :{column}" for column in (
        "stopped_at", "duration_seconds", "paused_seconds", "pause_events", "percent_complete", "watched", "progress_ticks")),
    # Two devices can write to the same play, and the first sightings after a break say less than the record
    *(f"{column} = CASE WHEN {cost_sql(by)} > {cost_sql(f':{by}')} THEN {column} ELSE :{column} END"
      for by, columns in (("play_method", ["play_method"]), ("stream_kind", ["stream_kind", *TRANSCODING_COLUMNS]))
      for column in columns),
])


async def write_progress(db: aiosqlite.Connection, history_id: int, data: dict):
    """Update an in-progress history record. Also how it is played, which Emby corrects after the start:
    a play keeps the most expensive play method and stream kind it had, with the details of that kind.

    data has the item_type and all STREAM_COLUMNS. Does not commit."""
    await db.execute(f"UPDATE history SET {_PROGRESS} WHERE id = :id", {"id": history_id, **data, "stream_kind": kind_of(data)})


async def update_active_history(db: aiosqlite.Connection, history_id: int, data: dict):
    """The same for a single record, and commits."""
    await write_progress(db, history_id, data)
    await db.commit()


SORTABLE_COLUMNS = {
    "date": "started_at",
    "user": "user_name",
    "title": "COALESCE(series_name, item_name)",
    "started": "started_at",
    "stopped": "stopped_at",
    "duration": "duration_seconds",
    "play_method": "play_method",
    "player": "device_name",
    "product": "client",
    "ip": "ip_address",
}


@dataclass(frozen=True)
class ChartPart:
    """What a click on a part of a chart leads to: only the plays that this part counts, apart from their stream
    kind, which the history can filter anyway. Part of the key of the cached count, so it must stay hashable."""

    period: Period | None = None
    client: str | None = None  # some apps have an empty name
    reasons: tuple[str, ...] = ()  # as Emby calls them, or NO_REASON. One of them is enough
    only_counted: bool = False  # without the plays that are too short for the statistics

    @property
    def parameters(self) -> dict[str, list[str]]:
        """Those of a link to it. get_chart_part in web/deps.py reads them."""
        found = {}
        if self.period:
            found |= {"from": [self.period.first_day.isoformat()], "to": [self.period.last_day.isoformat()]}
        if self.client is not None:
            found["client"] = [self.client]
        if self.reasons:
            found["reason"] = [*self.reasons]
        if self.only_counted:
            found["counted"] = ["1"]
        return found

    @property
    def sql(self) -> str:
        sql = ""
        if self.period:
            sql += " AND started_at >= ? AND started_at < ?"
        if self.client is not None:
            sql += " AND client = ?"
        if self.reasons:
            given = f"SELECT 1 FROM json_each({REASONS_SQL}) WHERE value"
            sql += f" AND {IS_TRANSCODE_SQL} AND (EXISTS ({given} IN (SELECT value FROM json_each(?)))"
            sql += f" OR NOT EXISTS ({given} <> ''))" if NO_REASON in self.reasons else ")"
        if self.only_counted:
            sql += f" AND duration_seconds >= {MIN_PLAY_SECONDS}"
        return sql

    @property
    def params(self) -> list[str]:
        params = [*self.period.bounds] if self.period else []
        if self.client is not None:
            params.append(self.client)
        if self.reasons:
            params.append(json.dumps(self.reasons))
        return params


WHOLE_HISTORY = ChartPart()


async def get_history(
    db: aiosqlite.Connection,
    scope: PlayScope,
    limit: int = 50,
    offset: int = 0,
    item_type: str | None = None,
    play_method: str | None = None,
    stream_kind: str | None = None,
    search: str | None = None,
    sort_by: str = "date",
    sort_order: str = "desc",
    part: ChartPart = WHOLE_HISTORY,
) -> list[dict]:
    query = f"SELECT * FROM current_history WHERE 1=1{scope.sql}{part.sql}"
    params: list = [*scope.params, *part.params]

    if item_type:
        query += " AND item_type = ?"
        params.append(item_type)
    if play_method:
        query += " AND play_method = ?"
        params.append(play_method)
    if stream_kind:
        query += " AND stream_kind IS ?"
        params.append(None if stream_kind == "Unknown" else stream_kind)
    if search:
        query += " AND (item_name LIKE ? OR series_name LIKE ? OR user_name LIKE ? OR client LIKE ? OR device_name LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term, term, term, term])

    col = SORTABLE_COLUMNS.get(sort_by, "started_at")
    direction = "ASC" if sort_order == "asc" else "DESC"
    # Without the ID, pages could repeat or skip plays that are equal in that column
    if sort_by == "title":
        tie = f"season_number {direction}, episode_number {direction}, id"
    elif col == "started_at":
        tie = f"id {direction}"
    else:
        tie = "id"
    query += f" ORDER BY {col} {direction}, {tie} LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor = await db.execute(query, params)
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]


@cached
async def get_history_count(
    db: aiosqlite.Connection,
    scope: PlayScope,
    item_type: str | None = None,
    play_method: str | None = None,
    stream_kind: str | None = None,
    search: str | None = None,
    part: ChartPart = WHOLE_HISTORY,
) -> int:
    # Only a search reads the current series name
    query = f"SELECT COUNT(*) FROM {'current_history' if search else 'history'} WHERE 1=1{scope.sql}{part.sql}"
    params: list = [*scope.params, *part.params]

    if item_type:
        query += " AND item_type = ?"
        params.append(item_type)
    if play_method:
        query += " AND play_method = ?"
        params.append(play_method)
    if stream_kind:
        query += " AND stream_kind IS ?"
        params.append(None if stream_kind == "Unknown" else stream_kind)
    if search:
        query += " AND (item_name LIKE ? OR series_name LIKE ? OR user_name LIKE ? OR client LIKE ? OR device_name LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term, term, term, term])

    cursor = await db.execute(query, params)
    row = await cursor.fetchone()
    return row[0]


async def find_recent_history(
    db: aiosqlite.Connection, user_id: str, item_id: str
) -> dict | None:
    """Find a recent history record for the same user+item (for session merging).

    The window of SAME_PLAY is a day, so that pause-resume cycles
    and short breaks are consolidated into a single history entry.
    Imported plays stay as they are.
    """
    cursor = await db.execute(
        "SELECT * FROM history WHERE user_id = ? AND item_id = ? "
        "AND NOT EXISTS (SELECT 1 FROM play_origins WHERE history_id = history.id) "
        "ORDER BY stopped_at DESC, id DESC LIMIT 1",
        [user_id, item_id],
    )
    row = await cursor.fetchone()
    if not row:
        return None
    record = dict(row)
    # Check if it was stopped recently enough to merge
    from datetime import datetime, timezone
    try:
        stopped = datetime.fromisoformat(record["stopped_at"])
        if datetime.now(timezone.utc) - stopped < SAME_PLAY:
            return record
    except (ValueError, TypeError, KeyError):
        pass
    return None


async def merge_history(db: aiosqlite.Connection, history_id: int, data: dict):
    """Merge a new session into an existing history record (update stop time, accumulate duration/pause)."""
    await db.execute(
        "UPDATE history SET stopped_at = ?, duration_seconds = ?, paused_seconds = ?, "
        "percent_complete = ?, watched = ?, progress_ticks = ?, stream_info = ? WHERE id = ?",
        [
            data["stopped_at"],
            data["duration_seconds"],
            data["paused_seconds"],
            data["percent_complete"],
            data["watched"],
            data.get("progress_ticks", 0),
            data.get("stream_info", "{}"),
            history_id,
        ],
    )
    await db.commit()


async def get_history_by_id(db: aiosqlite.Connection, history_id: int) -> dict | None:
    cursor = await db.execute(
        "SELECT *, EXISTS (SELECT 1 FROM play_origins WHERE history_id = h.id) AS imported "
        "FROM current_history h WHERE id = ?", [history_id]
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


@cached
async def has_imported_plays(db: aiosqlite.Connection) -> bool:
    cursor = await db.execute("SELECT 1 FROM play_origins o JOIN history h ON h.id = o.history_id LIMIT 1")
    return await cursor.fetchone() is not None


def keep_import_boundary_sql(condition: str) -> str:
    """Statement to run before the plays that match the condition, or their origins, are deleted."""
    return f"""INSERT INTO deleted_own_plays_start (id, started_at)
               SELECT 1, MIN(started_at) FROM history
               WHERE {condition} AND {OWN_PLAY}
               HAVING COUNT(*) > 0
               ON CONFLICT(id) DO UPDATE SET started_at = MIN(started_at, excluded.started_at)"""


async def delete_history(db: aiosqlite.Connection, history_id: int) -> bool:
    """Delete a history record by ID. Returns True if a row was deleted."""
    await db.execute(keep_import_boundary_sql("id = ?"), [history_id])
    cursor = await db.execute("DELETE FROM history WHERE id = ?", [history_id])
    await db.commit()
    return cursor.rowcount > 0


async def get_latest_play_of_item(
    db: aiosqlite.Connection, scope: PlayScope, item_id: str
) -> dict | None:
    cursor = await db.execute(
        f"SELECT * FROM current_history WHERE item_id = ?{scope.sql} ORDER BY started_at DESC, id DESC LIMIT 1",
        [item_id, *scope.params],
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


async def get_latest_play_of_series(
    db: aiosqlite.Connection, scope: PlayScope, series_name: str
) -> dict | None:
    cursor = await db.execute(
        f"SELECT * FROM current_history WHERE series_name = ?{scope.sql} ORDER BY started_at DESC, id DESC LIMIT 1",
        [series_name, *scope.params],
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


async def get_history_for_user(db: aiosqlite.Connection, user_id: str, limit: int = 50) -> list[dict]:
    """The latest plays of the person this user is."""
    person_scope = await get_person_scope(db, user_id)
    cursor = await db.execute(
        f"SELECT * FROM current_history WHERE TRUE{person_scope.sql} ORDER BY started_at DESC, id DESC LIMIT ?",
        [*person_scope.params, limit],
    )
    rows = await cursor.fetchall()
    return [dict(r) for r in rows]
