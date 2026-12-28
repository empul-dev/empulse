"""compare.py <old port> <new port> <work directory>: do both versions answer alike?"""

import re
import sqlite3
import sys
import tomllib
from pathlib import Path

import httpx

HEADERS = ("x-frame-options", "x-content-type-options", "referrer-policy", "permissions-policy", "content-type")
ROOT = Path(__file__).parent.parent.parent
VERSIONS = "|".join(
    re.escape(tomllib.loads((source / "pyproject.toml").read_text())["project"]["version"])
    for source in (ROOT, ROOT / "build/bench/old")
)
COUNTED = "SELECT id FROM history WHERE duration_seconds >= 600 ORDER BY started_at DESC LIMIT 1"


def login(port: str) -> httpx.Client:
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
    client.headers["Origin"] = str(client.base_url).rstrip("/")
    client.post("/login", data={"password": "bench"})
    return client


def urls(db: sqlite3.Connection, api_source: str) -> list[str]:
    """Every page and endpoint that only reads, with the parameters that matter."""

    def column(sql: str) -> list:
        return [row[0] for row in db.execute(sql)]

    users = column("SELECT user_id FROM history GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 4")
    movies = column("SELECT item_id FROM history WHERE item_type = 'Movie' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 6")
    plays = column("SELECT id FROM history ORDER BY id DESC LIMIT 5")
    year = column("SELECT strftime('%Y', MAX(started_at)) FROM history")[0]
    series = db.execute(
        "SELECT series_id, series_name FROM history WHERE series_id <> '' GROUP BY 2 ORDER BY COUNT(*) DESC LIMIT 6"
    ).fetchall()

    found = [
        f"/api{chart}?days={days}{metric}"
        for chart in re.findall(r'"(/charts/[^"{]+)"', api_source)
        for days in (1, 7, 30, 90, 365)
        for metric in ("", "&metric=duration")
    ]
    found += [f"/api/stats-cards?days={days}&metric={m}" for days in (1, 30, 365) for m in ("plays", "duration")]
    found += [
        f"/api/history-table?{query}"
        for query in (
            "", "page=3", "search=the", "search=bob&page=2", "item_type=Movie", "play_method=Transcode",
            "sort_by=user&sort_order=asc", "sort_by=duration", f"user_id={users[0]}",
        )
    ]
    found += [
        f"/api/unwatched-table?{query}"
        for query in ("", "page=4", "sort=year_desc", "search=title 01", "sort=name_desc&page_size=20&page=9")
    ]
    found += [
        "/", "/history", "/graphs", "/libraries", "/libraries/Movie", "/libraries/Episode", "/cleanup", "/diary",
        "/settings", "/reviews", "/login", "/missing", "/api/review-banner/posters", "/api/now-playing",
        "/api/recently-added", "/api/export/history?format=json", "/api/export/history?search=the",
        "/api/display-settings", "/api/timezones", "/api/img/900001?w=300", "/api/img/backdrop/900001",
        "/static/css/style.css", "/static/js/app.js",
    ]
    found += [
        f"/users?sort_by={key}&sort_order={order}"
        for key in ("user", "plays", "duration", "last_seen")
        for order in ("asc", "desc")
    ]
    for user in users:
        found += [
            f"/users/{user}", f"/users/{user}/review", f"/api/users/{user}/review?year={year}",
            f"/api/charts/user/{user}/daily-plays?days=30", f"/api/charts/user/{user}/by-type",
            f"/api/img/user/{user}?name=x", f"/users/{user}/diary", f"/api/users/{user}/diary", f"/api/users/{user}/diary/seen",
        ]
    found += [f"/api/charts/library/{kind}/daily-plays" for kind in ("Movie", "Episode")]
    found += [f"/item/{item}?{httpx.QueryParams(type='series', name=name)}" for item, name in series]
    found += [f"/item/{item}" for item in movies]
    return found + [f"/api/history-detail/{play}" for play in plays]


def content(response: httpx.Response) -> str | bytes:
    if not response.headers.get("content-type", "").startswith(("text", "application/json")):
        return response.content
    # What differs in every start or release: nonces, asset URLs and the version in the page
    return re.sub(rf'nonce="[^"]*"|\?v=[\w.-]+|(?<![\d.])({VERSIONS})(?![\d.])', "", response.text)


def words(text: str | bytes) -> list | bytes:
    return sorted(re.findall(r"[^\s<>,{}\[\]]+", text)) if isinstance(text, str) else text


def compare(old: httpx.Client, new: httpx.Client, paths: list[str]) -> bool:
    different = reordered = 0
    for path in paths:
        expected = old.get(path)
        for answer in (new.get(path), new.get(path)):  # the second one can come from a cache
            same_kind = answer.status_code == expected.status_code and all(
                answer.headers.get(name) == expected.headers.get(name) for name in HEADERS
            )
            if same_kind and content(answer) == content(expected):
                continue
            if same_kind and words(content(answer)) == words(content(expected)):
                reordered += 1
                print("  only the order differs:", path)
            else:
                different += 1
                print("  DIFFERENT:", path, expected.status_code, answer.status_code)
            break
    print(f"{len(paths)} URLs: {different} different, {reordered} in another order")
    return not different


def check(name: str, passed: bool) -> bool:
    print(f"{'ok' if passed else 'FAILED'}: {name}")
    return passed


def main(old_port: str, new_port: str, work: str) -> bool:
    old, new = login(old_port), login(new_port)
    db = sqlite3.connect(Path(work, new_port, "empulse.db"))
    passed = compare(old, new, urls(db, Path(work, "old/empulse/web/api.py").read_text()))

    def plays() -> int:
        return new.get("/api/charts/period-comparison?days=365").json()["current"]["plays"]

    before = plays()
    new.delete(f"/api/history/{db.execute(COUNTED).fetchone()[0]}").raise_for_status()
    passed &= check("a play deleted in the app is gone at once", plays() == before - 1)
    db.execute(f"DELETE FROM history WHERE id = ({COUNTED})")
    db.commit()
    passed &= check("so is one deleted over another connection", plays() == before - 2)

    cookies = dict(new.cookies)
    new.post("/logout")
    answer = httpx.get(f"{str(new.base_url).rstrip('/')}/history", cookies=cookies)
    return check("a session cannot be used after logout", answer.status_code == 302) and passed


if __name__ == "__main__":
    sys.exit(not main(*sys.argv[1:]))
