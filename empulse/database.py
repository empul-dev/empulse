import aiosqlite
import logging
from contextlib import contextmanager
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Iterator

from empulse.config import settings
from empulse.backups import prepare_backup, prune_backups, read_release, run_io
from empulse.db import persons as persons_db, servers as servers_db
from empulse.period import register_sql_functions
from empulse.stream_kind import KIND_COLUMNS, MIGRATION_COLUMNS, corrects_method, cost, earlier_stream_kind, stream_kind
from empulse.version import get_version

logger = logging.getLogger("empulse.db")

_db: aiosqlite.Connection | None = None

# Minimum watched seconds for a history row to count as a real "play". Trivial
# rows (false starts, samples) stay in the history table but are excluded from
# all stat/count queries via the counted_plays and recorded_plays views.
# ponytail: 600s (10 min) matches the user's "9-min sample isn't a play"; lower it if
# short-runtime items (music videos, anime shorts) legitimately get dropped from counts.
MIN_PLAY_SECONDS = 600

# The history with every series under the name it has in Emby now. Columns are listed
# because h.* would keep the old series_name and add the new one as a second column.
_CURRENT_HISTORY = """current_history AS
SELECT h.id, h.session_key, h.user_id, h.user_name, h.client, h.device_name, h.ip_address,
       h.item_id, h.item_name, h.item_type,
       COALESCE(s.current_name, h.series_name) AS series_name,
       h.series_id, h.season_number, h.episode_number, h.year, h.runtime_ticks, h.progress_ticks,
       h.play_method, h.transcode_video_codec, h.transcode_audio_codec, h.video_decision,
       h.audio_decision, h.stream_info, h.started_at, h.stopped_at, h.duration_seconds,
       h.paused_seconds, h.pause_events, h.percent_complete, h.watched, h.server_id, h.person_id, h.stream_kind
FROM history h
LEFT JOIN series_identity s ON h.item_type = 'Episode' AND s.series_id = h.series_id
     AND s.series_name = h.series_name"""

# movie_key is equal for all versions of one movie; link_id is the ID Emby has it
# under now. Everything else, and movies not identified yet, stands for itself.
# Also has the plays that are too short to count, which only the diary needs.
NAMED_PLAYS = """SELECT h.*, COALESCE(h.person_id, h.user_id) AS person,
       COALESCE(m.movie_key, 'item:' || h.item_id) AS movie_key,
       COALESCE(m.link_id, h.item_id) AS link_id
FROM current_history h
LEFT JOIN movie_identity m ON h.item_type = 'Movie' AND m.item_id = h.item_id
     AND m.title = COALESCE(h.item_name, '') AND m.year = COALESCE(h.year, 0)"""

_COUNTED_PLAYS = f"""counted_plays AS
{NAMED_PLAYS}
WHERE h.duration_seconds >= {MIN_PLAY_SECONDS}"""

# Counted plays under the names they were played with. SQLite does not drop an unused LEFT
# JOIN from an aggregate, so queries that need neither the current series_name nor
# movie_key are several times faster with this view.
_RECORDED_PLAYS = f"""recorded_plays AS
SELECT *, COALESCE(person_id, user_id) AS person FROM history WHERE duration_seconds >= {MIN_PLAY_SECONDS}"""

# They cover the statistics, which then never load the wide rows with their stream_info.
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_history_plays_by_time ON history(started_at, duration_seconds,
    item_type, user_id, user_name, client, play_method, percent_complete, stopped_at,
    series_name, series_id, item_id, item_name, year, server_id, person_id, stream_kind, device_name);
CREATE INDEX IF NOT EXISTS idx_history_plays_by_user ON history(user_id, started_at,
    duration_seconds, item_type, series_name, series_id, item_id, item_name, year, server_id, person_id);
CREATE INDEX IF NOT EXISTS idx_history_plays_by_type ON history(item_type, started_at,
    duration_seconds, user_id, user_name, series_name, series_id, item_id, item_name, year, server_id, person_id);
CREATE INDEX IF NOT EXISTS idx_history_series_name ON history(series_name, started_at);
CREATE INDEX IF NOT EXISTS idx_movie_identity_key ON movie_identity(movie_key);
"""

_TABLES = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT UNIQUE NOT NULL,
    user_id TEXT,
    user_name TEXT,
    client TEXT,
    device_name TEXT,
    ip_address TEXT,
    item_id TEXT,
    item_name TEXT,
    item_type TEXT,
    series_name TEXT,
    series_id TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    year INTEGER,
    runtime_ticks INTEGER DEFAULT 0,
    progress_ticks INTEGER DEFAULT 0,
    is_paused INTEGER DEFAULT 0,
    play_method TEXT,
    transcode_video_codec TEXT,
    transcode_audio_codec TEXT,
    video_decision TEXT,
    audio_decision TEXT,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    state TEXT DEFAULT 'playing'
);

CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT NOT NULL,
    user_id TEXT,
    user_name TEXT,
    client TEXT,
    device_name TEXT,
    ip_address TEXT,
    item_id TEXT,
    item_name TEXT,
    item_type TEXT,
    series_name TEXT,
    series_id TEXT,
    season_number INTEGER,
    episode_number INTEGER,
    year INTEGER,
    runtime_ticks INTEGER DEFAULT 0,
    progress_ticks INTEGER DEFAULT 0,
    play_method TEXT,
    transcode_video_codec TEXT,
    transcode_audio_codec TEXT,
    video_decision TEXT,
    audio_decision TEXT,
    stream_info TEXT DEFAULT '{}',
    started_at TEXT NOT NULL,
    stopped_at TEXT NOT NULL,
    duration_seconds INTEGER DEFAULT 0,
    paused_seconds INTEGER DEFAULT 0,
    pause_events TEXT DEFAULT '[]',
    percent_complete REAL DEFAULT 0,
    watched INTEGER DEFAULT 0,
    server_id INTEGER,  -- servers.id, NULL if unknown
    person_id TEXT,  -- users.person_id of the user
    stream_kind TEXT  -- see stream_kind.py, NULL if unknown
);

CREATE INDEX IF NOT EXISTS idx_history_item_id ON history(item_id);

-- API keys and the configured addresses stay out, because backups contain the database.
CREATE TABLE IF NOT EXISTS servers (
    id INTEGER PRIMARY KEY,
    emby_id TEXT UNIQUE NOT NULL,
    id_prefix TEXT NOT NULL,
    -- As Emby last reported them, for when it does not answer
    name TEXT,
    version TEXT,
    address TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emby_user_id TEXT UNIQUE NOT NULL,
    username TEXT,
    is_admin INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 0,
    presence TEXT NOT NULL DEFAULT 'present',
    was_removed INTEGER NOT NULL DEFAULT 0,  -- before their server was disconnected
    is_missing INTEGER NOT NULL DEFAULT 0,  -- when their server last answered, also while it could be a copy of another
    server_id TEXT,  -- servers.emby_id
    thumb_url TEXT,
    last_seen TEXT,
    total_plays INTEGER DEFAULT 0,
    total_duration INTEGER DEFAULT 0,
    person_id TEXT,  -- users.emby_user_id of the main user, NULL if not linked, see db/persons.py
    language TEXT,  -- this and the next three: their own display choice, NULL without one
    date_format TEXT,
    time_format TEXT,
    week_start TEXT
);

CREATE TABLE IF NOT EXISTS libraries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emby_library_id TEXT UNIQUE NOT NULL,
    name TEXT,
    library_type TEXT,
    item_count INTEGER DEFAULT 0,
    child_count INTEGER,
    server_id INTEGER  -- servers.id
);

CREATE TABLE IF NOT EXISTS server_info (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    server_name TEXT,
    version TEXT,
    local_address TEXT,
    wan_address TEXT,
    os TEXT
);

CREATE TABLE IF NOT EXISTS login_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT UNIQUE NOT NULL,
    emby_user_id TEXT,
    username TEXT,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip_address TEXT,
    user_agent TEXT,
    revoked INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_login_sessions_token ON login_sessions(token_hash);

CREATE TABLE IF NOT EXISTS play_time_repairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS play_time_changes (
    repair_id INTEGER NOT NULL,
    history_id INTEGER NOT NULL,
    old_seconds INTEGER NOT NULL,
    new_seconds INTEGER NOT NULL,
    undone_at TEXT,
    PRIMARY KEY (repair_id, history_id)
);

CREATE TABLE IF NOT EXISTS display_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    date_format TEXT DEFAULT 'YYYY-MM-DD',
    time_format TEXT DEFAULT '24h',
    week_start TEXT DEFAULT 'monday',
    timezone TEXT DEFAULT 'UTC'
);

CREATE TABLE IF NOT EXISTS movie_identity (
    item_id TEXT NOT NULL,
    title TEXT NOT NULL,
    year INTEGER NOT NULL,
    movie_key TEXT NOT NULL,
    link_id TEXT NOT NULL,
    source TEXT NOT NULL,
    imdb_key TEXT NOT NULL,
    current INTEGER NOT NULL,
    PRIMARY KEY (item_id, title, year)
);

CREATE TABLE IF NOT EXISTS series_identity (
    series_id TEXT NOT NULL,
    series_name TEXT NOT NULL,
    current_name TEXT NOT NULL,
    PRIMARY KEY (series_id, series_name)
);

-- Where Emby has a series now that it no longer has under the ID it was played with.
CREATE TABLE IF NOT EXISTS readded_series (
    series_id TEXT NOT NULL,
    current_name TEXT NOT NULL,
    current_id TEXT NOT NULL,
    PRIMARY KEY (series_id, current_name)
);

-- Which row of the plugin Playback Reporting belongs to which imported play. A row stays when an
-- admin deletes the play, so that another import does not bring it back.
CREATE TABLE IF NOT EXISTS play_origins (
    origin TEXT PRIMARY KEY,
    history_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_play_origins_history ON play_origins(history_id);

-- Start of the earliest play Empulse recorded itself among those that were deleted. Without it,
-- the import boundary would move and an import could bring deleted plays back.
CREATE TABLE IF NOT EXISTS deleted_own_plays_start (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    started_at TEXT NOT NULL
);

-- Titles an admin keeps out of a user's year in review, stored as they were played: movie or
-- series ID with the title, for movies also the year. The identity tables know the current one.
CREATE TABLE IF NOT EXISTS review_hidden (
    user_id TEXT NOT NULL,
    item_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    title TEXT NOT NULL,
    year INTEGER NOT NULL,
    PRIMARY KEY (user_id, item_type, item_id, title, year)
);
"""

_VIEWS = f"""
CREATE VIEW IF NOT EXISTS {_CURRENT_HISTORY};
CREATE VIEW IF NOT EXISTS {_COUNTED_PLAYS};
CREATE VIEW IF NOT EXISTS {_RECORDED_PLAYS};
"""

SCHEMA = _TABLES + _VIEWS + _INDEXES


class SharedConnection(sqlite3.Connection):
    """Ends the transaction of a write that found the database locked.

    Python begins one before the write and leaves it open when the write fails. It would keep
    its old view of the database, with which every later write fails too.
    """

    def execute(self, *args):
        with self._ending_locked_transaction():
            return super().execute(*args)

    def executemany(self, *args):
        with self._ending_locked_transaction():
            return super().executemany(*args)

    @contextmanager
    def _ending_locked_transaction(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.OperationalError as error:
            # The low byte is the kind of error, the rest says why.
            if error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
                # In WAL mode, a transaction that has written holds the lock and cannot get this error,
                # so there is nothing to save or lose. Not a rollback, see db/cached.py.
                self.commit()
            raise


async def close_db() -> None:
    global _db
    if _db is not None:
        db, _db = _db, None
        await db.close()


async def _apply_schema(db: aiosqlite.Connection) -> None:
    # executescript commits an existing transaction, so BEGIN belongs inside.
    # The indexes need columns that _migrate adds to an older database.
    await db.executescript("BEGIN IMMEDIATE;\n" + _TABLES)
    await _migrate(db)


async def check_migrates(path: Path) -> None:
    """Run startup schema setup on a throwaway copy, so a restore cannot block startup."""
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "check.db"
        await run_io(shutil.copyfile, path, copy)
        db = await aiosqlite.connect(str(copy))
        db.row_factory = aiosqlite.Row
        try:
            await register_sql_functions(db)
            await _apply_schema(db)
        finally:
            await db.close()


async def init_db() -> None:
    global _db
    await close_db()
    db_path = Path(settings.db_path)
    in_memory = str(db_path) == ":memory:"
    if not in_memory:
        db_path = db_path.resolve()
        marker = db_path.with_name(f".{db_path.name}.restore-in-progress")
        if marker.exists():
            raise RuntimeError(f"Interrupted restore requires recovery; see {marker}")
    release = get_version()
    needs_backup = False
    if not in_memory and db_path.exists() and db_path.stat().st_size:
        previous = await run_io(read_release, db_path)
        needs_backup = previous != release
        if needs_backup:
            # This runs before PRAGMA, schema creation, or any migration writes.
            await run_io(
                prepare_backup, db_path, previous, release, settings.secret_key,
            )

    db = await aiosqlite.connect(str(db_path), factory=SharedConnection)
    db.row_factory = aiosqlite.Row
    try:
        await register_sql_functions(db)
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA busy_timeout=5000")
        await _apply_schema(db)
        await db.execute("DELETE FROM sessions")
        await db.execute(
            "CREATE TABLE IF NOT EXISTS app_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        await db.execute(
            "INSERT INTO app_metadata (key, value) VALUES ('release', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", [release],
        )
        await db.commit()
    except BaseException:
        try:
            await db.rollback()
        finally:
            await db.close()
        raise
    _db = db
    if not in_memory:
        try:
            await run_io(prune_backups, db_path, settings.backup_retention)
        except Exception:
            logger.exception("Could not prune old backups; the verified backup is retained")
    logger.info("Database ready at %s for release %s", db_path, release)


def _statements(script: str) -> list[str]:
    """For the migration, which executescript would commit halfway."""
    return [statement for statement in script.split(";") if statement.strip()]


async def _last_release(db: aiosqlite.Connection) -> str | None:
    """The version that used the database before, None if it did not leave its number yet."""
    if not await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_metadata'"):
        return None
    rows = list(await db.execute_fetchall("SELECT value FROM app_metadata WHERE key = 'release'"))
    return rows[0][0] if rows else None


async def _migrate(db: aiosqlite.Connection):
    """Upgrade older databases while preserving retained application data."""
    # Retired notification and newsletter tables are no longer used.
    await db.execute("DROP TABLE IF EXISTS notification_log")
    await db.execute("DROP TABLE IF EXISTS notification_channels")
    await db.execute("DROP TABLE IF EXISTS newsletter_config")

    cursor = await db.execute("PRAGMA table_info(history)")
    cols = {row[1] for row in await cursor.fetchall()}
    if "stream_info" not in cols:
        await db.execute("ALTER TABLE history ADD COLUMN stream_info TEXT DEFAULT '{}'")
        logger.info("Migration: added stream_info column to history")

    # Add enabled column to users if missing
    cursor = await db.execute("PRAGMA table_info(users)")
    user_cols = {row[1] for row in await cursor.fetchall()}
    if "enabled" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN enabled INTEGER DEFAULT 0")
        # Auto-enable existing admins
        await db.execute("UPDATE users SET enabled = 1 WHERE is_admin = 1")
        logger.info("Migration: added enabled column to users")
    if "presence" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN presence TEXT NOT NULL DEFAULT 'present'")
        logger.info("Migration: added presence column to users")
    if "server_id" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN server_id TEXT")
        logger.info("Migration: added server_id column to users")
    if "was_removed" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN was_removed INTEGER NOT NULL DEFAULT 0")
        logger.info("Migration: added was_removed column to users")

    if "is_missing" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN is_missing INTEGER NOT NULL DEFAULT 0")
        logger.info("Migration: added is_missing column to users")
    if "person_id" not in user_cols:
        await db.execute("ALTER TABLE users ADD COLUMN person_id TEXT")
        logger.info("Migration: added person_id column to users")
    for column in ("language", "date_format", "time_format", "week_start"):
        if column not in user_cols:
            await db.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
            logger.info("Migration: added %s column to users", column)

    if "pause_events" not in cols:
        await db.execute(
            "ALTER TABLE history ADD COLUMN pause_events TEXT DEFAULT '[]'"
        )
        logger.info("Migration: added pause_events column to history")

    # Add child_count to libraries (episode count for TV, NULL otherwise)
    cursor = await db.execute("PRAGMA table_info(libraries)")
    lib_cols = {row[1] for row in await cursor.fetchall()}
    if "child_count" not in lib_cols:
        await db.execute("ALTER TABLE libraries ADD COLUMN child_count INTEGER")
        logger.info("Migration: added child_count column to libraries")

    if "server_id" not in cols:
        await db.execute("ALTER TABLE history ADD COLUMN server_id INTEGER")
        logger.info("Migration: added server_id column to history")
    if "person_id" not in cols:
        await db.execute("ALTER TABLE history ADD COLUMN person_id TEXT")
        logger.info("Migration: added person_id column to history")
    if "stream_kind" not in cols:
        await db.execute("ALTER TABLE history ADD COLUMN stream_kind TEXT")
        logger.info("Migration: added stream_kind column to history")
    # With every start, because an earlier version can have recorded plays meanwhile, or gone on with some
    was_corrected = corrects_method(await _last_release(db))
    for name, function, columns in (
        ("earlier_stream_kind", lambda play: earlier_stream_kind(play, was_corrected), MIGRATION_COLUMNS),
        ("stream_kind", stream_kind, KIND_COLUMNS),
    ):
        await db.create_function(
            name, len(columns),
            lambda *values, function=function, columns=columns: function(dict(zip(columns, values))), deterministic=True,
        )
    await db.create_function("stream_cost", 1, cost, deterministic=True)
    await db.execute(
        f"UPDATE history SET stream_kind = earlier_stream_kind({', '.join(MIGRATION_COLUMNS)}) "
        "WHERE stream_kind IS NULL AND play_method IS NOT NULL"
    )
    kind = f"stream_kind({', '.join(KIND_COLUMNS)})"
    await db.execute(f"UPDATE history SET stream_kind = {kind} WHERE stream_cost({kind}) > stream_cost(stream_kind)")
    if "server_id" not in lib_cols:
        await db.execute("ALTER TABLE libraries ADD COLUMN server_id INTEGER")
        logger.info("Migration: added server_id column to libraries")
    server_cols = {row[1] for row in await db.execute_fetchall("PRAGMA table_info(servers)")}
    for column in ("name", "version", "address"):
        if column not in server_cols:
            await db.execute(f"ALTER TABLE servers ADD COLUMN {column} TEXT")
    await servers_db.add_earlier_servers(db)
    await servers_db.assign_plays(db)
    for sql in persons_db.SETTLE:  # an earlier version can have recorded plays or deleted users meanwhile
        await db.execute(sql)

    # Ensure login_sessions table exists (for pre-existing DBs)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS login_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT UNIQUE NOT NULL,
            emby_user_id TEXT,
            username TEXT,
            role TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            ip_address TEXT,
            user_agent TEXT,
            revoked INTEGER DEFAULT 0
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_login_sessions_token ON login_sessions(token_hash)"
    )

    # Each of these is the beginning of one of the _INDEXES, which serve the same queries.
    for name in ("user_id", "started_at", "item_type", "user_started"):
        await db.execute(f"DROP INDEX IF EXISTS idx_history_{name}")

    for name, newest in (("time", "device_name"), ("user", "person_id"), ("type", "person_id")):
        index = f"idx_history_plays_by_{name}"
        columns = {row[2] for row in await db.execute_fetchall(f"PRAGMA index_info({index})")}
        if newest not in columns:
            await db.execute(f"DROP INDEX IF EXISTS {index}")
    for statement in _statements(_INDEXES):
        await db.execute(statement)

    # Ensure display_settings table exists (for pre-existing DBs)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS display_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            date_format TEXT DEFAULT 'YYYY-MM-DD',
            time_format TEXT DEFAULT '24h',
            week_start TEXT DEFAULT 'monday',
            timezone TEXT DEFAULT 'UTC'
        )
    """)

    # Recreate the views (drop+create so tuning MIN_PLAY_SECONDS
    # takes effect on restart). Stats/count queries read counted_plays and recorded_plays; the history
    # table keeps every row so the history page still shows sub-threshold plays.
    await db.execute("DROP VIEW IF EXISTS counted_plays")
    await db.execute("DROP VIEW IF EXISTS recorded_plays")
    await db.execute("DROP VIEW IF EXISTS current_history")
    for statement in _statements(_VIEWS):
        await db.execute(statement)

    # Null out implausible stored transcode framerates (Emby sometimes reports
    # absurd values like 5792 fps). New captures are clamped in the processor;
    # this cleans historical rows so the UI falls back to the source framerate.
    # Idempotent: matches 0 rows once cleaned.
    await db.execute(
        "UPDATE history "
        "SET stream_info = json_set(stream_info, '$.transcode.framerate', null) "
        "WHERE json_extract(stream_info, '$.transcode.framerate') > 240"
    )

    # Clamp historically inflated playback durations. Before the accumulated-total
    # cap in the processor, a repeatedly re-merged session could grow to many times
    # the item's runtime (seen: 470x -> 82694-day user totals). Clamp any row that
    # exceeds 1.5x its runtime to 1.5x. Idempotent: matches 0 rows once cleaned.
    await db.execute(
        "UPDATE history "
        "SET duration_seconds = CAST(runtime_ticks / 10000000.0 * 1.5 AS INTEGER) "
        "WHERE runtime_ticks > 0 "
        "  AND duration_seconds > runtime_ticks / 10000000.0 * 1.5"
    )

    # Cleanup expired login sessions
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    await db.execute("DELETE FROM login_sessions WHERE expires_at < ?", [now])


def get_db() -> aiosqlite.Connection:
    assert _db is not None, "Database not initialized"
    return _db
