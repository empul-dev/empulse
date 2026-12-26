"""make_db.py <database> <directory> <plays>: small.db with the real plays, big.db with many made from them."""

import random
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

USERS = 40
YEARS = 3
VARIANTS = 12  # times as many titles as in the source

parse = datetime.fromisoformat


def shifted(rows: list[dict], now: datetime) -> list[dict]:
    """The same plays, with the last one today."""
    shift = timedelta(days=(now - max(parse(row["started_at"]) for row in rows)).days)
    return [
        {
            **row,
            "started_at": (parse(row["started_at"]) + shift).isoformat(),
            "stopped_at": (parse(row["stopped_at"]) + shift).isoformat(),
        }
        for row in rows
    ]


def multiplied(rows: list[dict], count: int, now: datetime) -> list[dict]:
    """Plays of many users and titles over some years. A few users watch most."""
    plays = []
    for _ in range(count):
        row = dict(random.choice(rows))
        user = min(int(random.expovariate(0.12)), USERS - 1)
        row["user_id"], row["user_name"] = f"{user:032x}", f"user{user}"
        if variant := random.randrange(VARIANTS):
            row["item_id"] = f"{row['item_id']}{variant}"
            if row["series_id"]:
                row["series_id"] = f"{row['series_id']}{variant}"
            title = "series_name" if row["series_name"] else "item_name"
            row[title] = f"{row[title] or ''} {variant}"
        started = parse(row["started_at"])
        length = parse(row["stopped_at"]) - started
        # Any day, but the time of day of the real play
        day = now - timedelta(days=random.random() * YEARS * 365)
        new_start = day.replace(hour=started.hour, minute=started.minute)
        if new_start > now:
            new_start -= timedelta(days=1)
        row["started_at"], row["stopped_at"] = new_start.isoformat(), (new_start + length).isoformat()
        plays.append(row)
    plays.sort(key=lambda row: row["started_at"])
    return [{**row, "id": i} for i, row in enumerate(plays, 1)]


def write(source: sqlite3.Connection, target: Path, plays: list[dict]) -> None:
    db = sqlite3.connect(target)
    source.backup(db)
    db.execute("DELETE FROM history")
    columns = list(plays[0])
    db.executemany(
        f"INSERT INTO history ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
        [tuple(row.values()) for row in plays],
    )
    db.execute(
        "INSERT OR IGNORE INTO users (emby_user_id, username, enabled) SELECT DISTINCT user_id, user_name, 1 FROM history"
    )
    # The simulated Emby is the server all of this comes from, or it would count as a further one
    db.execute("UPDATE users SET server_id = 'bench'")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'servers'").fetchone():
        db.execute("DELETE FROM servers")
        db.execute("UPDATE history SET server_id = NULL")
    db.commit()
    db.close()
    print(f"{target.name}: {len(plays)} plays")


def main(source: str, directory: str, count: str) -> None:
    random.seed(1)
    now = datetime.now(timezone.utc)
    db = sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("SELECT * FROM history WHERE stopped_at IS NOT NULL")]
    if not rows:
        sys.exit(f"{source} has no plays")
    write(db, Path(directory, "small.db"), shifted(rows, now))
    write(db, Path(directory, "big.db"), multiplied(rows, int(count), now))


if __name__ == "__main__":
    main(*sys.argv[1:])
