"""What a series is called in Emby now, and under which ID. History keeps what was played."""

import aiosqlite

from empulse.play_scope import PlayScope

# (series_id, name it was played under). Not just the ID: another Emby server
# gives the same IDs to other series.
SeriesPk = tuple[str, str]
# (series_id it was played with, name it has now), as in the view current_history
CurrentSeries = tuple[str, str]


async def get_played_episodes(db: aiosqlite.Connection) -> list[dict]:
    """Every episode in the history, once for each name and runtime it was played with."""
    cursor = await db.execute(
        """SELECT DISTINCT series_id, series_name, item_id, item_name, runtime_ticks
           FROM history
           WHERE item_type = 'Episode' AND NULLIF(series_id, '') IS NOT NULL
                 AND NULLIF(series_name, '') IS NOT NULL"""
    )
    return [dict(r) for r in await cursor.fetchall()]


async def get_played_series(db: aiosqlite.Connection) -> set[CurrentSeries]:
    rows = await db.execute_fetchall(
        """SELECT DISTINCT series_id, series_name FROM current_history
           WHERE item_type = 'Episode' AND series_id <> '' AND series_name <> ''"""
    )
    return {(r[0], r[1]) for r in rows}


async def get_renamed(db: aiosqlite.Connection) -> dict[SeriesPk, str]:
    cursor = await db.execute("SELECT series_id, series_name, current_name FROM series_identity")
    return {(r[0], r[1]): r[2] for r in await cursor.fetchall()}


async def update_renamed(
    db: aiosqlite.Connection, changed: dict[SeriesPk, str], removed: list[SeriesPk]
) -> None:
    await db.executemany(
        "INSERT OR REPLACE INTO series_identity (series_id, series_name, current_name) VALUES (?, ?, ?)",
        [(*pk, name) for pk, name in changed.items()],
    )
    await db.executemany("DELETE FROM series_identity WHERE series_id = ? AND series_name = ?", removed)
    await db.commit()


async def get_current_ids(db: aiosqlite.Connection) -> dict[CurrentSeries, str]:
    """The IDs of series that Emby lacks under the one they were played with."""
    rows = await db.execute_fetchall("SELECT series_id, current_name, current_id FROM readded_series")
    return {(r[0], r[1]): r[2] for r in rows}


async def update_current_ids(db: aiosqlite.Connection, changed: dict[CurrentSeries, str], removed: list[CurrentSeries]) -> None:
    await db.executemany(
        "INSERT OR REPLACE INTO readded_series (series_id, current_name, current_id) VALUES (?, ?, ?)",
        [(*pk, current_id) for pk, current_id in changed.items()],
    )
    await db.executemany("DELETE FROM readded_series WHERE series_id = ? AND current_name = ?", removed)
    await db.commit()


async def get_current_name(db: aiosqlite.Connection, scope: PlayScope, item_id: str, name: str) -> str:
    """The current name of a series, given its ID or that of a played episode, and an old name."""
    cursor = await db.execute(
        f"""SELECT current_name FROM series_identity
           WHERE series_name = ? AND series_id IN (
               ?, (SELECT series_id FROM history WHERE item_id = ?{scope.sql} ORDER BY started_at DESC, id DESC LIMIT 1)
           )""",
        [name, item_id, item_id, *scope.params],
    )
    row = await cursor.fetchone()
    return row[0] if row else name
