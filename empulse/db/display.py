"""The display defaults of the installation (one row, id=1), and the own display choices of the users."""

from collections.abc import Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiosqlite

from empulse.formatting import FORMATS
from empulse.i18n import LANGUAGES

AUTOMATIC = "auto"  # NULL in the database, for which earlier versions use their own defaults
NOTHING_SAVED = {**dict.fromkeys(FORMATS, AUTOMATIC), "timezone": "UTC"}
CHOICES = {"language": tuple(LANGUAGES), **FORMATS}  # also the names of the columns in users


async def get_display_settings(db: aiosqlite.Connection) -> dict:
    cursor = await db.execute("SELECT * FROM display_settings WHERE id = 1")
    row = await cursor.fetchone()
    return _checked_settings(dict(row)) if row else dict(NOTHING_SAVED)


def _checked_settings(data: Mapping) -> dict:
    timezone = data.get("timezone") or NOTHING_SAVED["timezone"]
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        timezone = NOTHING_SAVED["timezone"]
    formats = {name: data.get(name) if data.get(name) in values else AUTOMATIC for name, values in FORMATS.items()}
    return {**formats, "timezone": timezone}


async def save_display_settings(db: aiosqlite.Connection, data: Mapping) -> dict:
    """What is unknown becomes automatic. Returns the saved settings."""
    saved = _checked_settings(data)
    await db.execute(
        """INSERT INTO display_settings (id, date_format, time_format, week_start, timezone)
           VALUES (1, :date_format, :time_format, :week_start, :timezone)
           ON CONFLICT(id) DO UPDATE SET
               date_format = excluded.date_format,
               time_format = excluded.time_format,
               week_start = excluded.week_start,
               timezone = excluded.timezone""",
        {name: None if value == AUTOMATIC else value for name, value in saved.items()},
    )
    await db.commit()
    return saved


def checked_choice(values: Mapping) -> dict:
    """All four, with None for what is not chosen or unknown."""
    return {name: values[name] if name in values.keys() and values[name] in known else None for name, known in CHOICES.items()}


async def get_own_choice(db: aiosqlite.Connection, user_id: str) -> dict:
    cursor = await db.execute(f"SELECT {', '.join(CHOICES)} FROM users WHERE emby_user_id = ?", [user_id])
    row = await cursor.fetchone()
    return checked_choice(dict(row) if row else {})


async def save_own_choice(db: aiosqlite.Connection, user_id: str, choice: Mapping) -> None:
    """Of this user only, not of those they are linked to."""
    await db.execute(
        f"UPDATE users SET {', '.join(f'{name} = :{name}' for name in CHOICES)} WHERE emby_user_id = :user_id",
        {**checked_choice(choice), "user_id": user_id},
    )
    await db.commit()
