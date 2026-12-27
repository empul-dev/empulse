"""The pages of users and libraries lead to the titles and users they show, with numbers that match."""

from datetime import datetime, timedelta, timezone

from empulse.db import history as history_db, stats as stats_db
from empulse.models import HistoryRecord
from empulse.period import Period
from empulse.play_scope import EVERYONE
from tests.test_web import client  # noqa: F401


async def play(db, number: int, **values) -> None:
    started = datetime.now(timezone.utc) - timedelta(days=1, hours=number)
    await history_db.insert_history(db, {
        "session_key": f"k{number}", "user_id": "u1", "user_name": "Mia", "client": "Emby Web", "item_type": "Movie",
        "started_at": started.isoformat(), "stopped_at": (started + timedelta(hours=1)).isoformat(),
        "duration_seconds": 3600, **values,
    })


async def test_most_watched_lead_to_their_pages(client):  # noqa: F811
    db = client._test_db
    await play(db, 1, item_id="m1", item_name="Prey")
    await play(db, 2, item_id="e1", item_name="Pilot", item_type="Episode", series_name="Law & Order #1", series_id="s1")

    series = 'href="/item/s1?type=series&amp;name=Law%20%26%20Order%20%231"'
    user_page = (await client.get("/users/u1")).text
    assert 'class="user-watched-item" href="/item/m1"' in user_page
    assert f'class="user-watched-item" {series}' in user_page
    movies, shows = [(await client.get(f"/libraries/{kind}")).text for kind in ("Movie", "Episode")]
    assert 'class="user-watched-item" href="/item/m1"' in movies
    assert f'class="user-watched-item" {series}' in shows
    assert "1 play · 1 user<" in movies
    for page in (user_page, movies, shows):
        assert "Last 30 days" in page


async def test_episode_without_a_series(client):  # noqa: F811
    db = client._test_db
    await play(db, 1, item_id="e1", item_name="Special", item_type="Episode")

    page = (await client.get("/libraries/Episode")).text
    assert 'title="Special"' in page and 'href="/item/e1"' in page
    assert 'class="item-user-name"' in (await client.get("/item/e1")).text  # who played it


async def test_only_known_libraries_have_a_page(client):  # noqa: F811
    assert (await client.get("/libraries/Audio")).status_code == 200
    assert (await client.get("/libraries/Nope")).status_code == 404


async def test_duration_ranks_libraries_and_platforms(client):  # noqa: F811
    db = client._test_db
    for number in range(3):
        await play(db, number, item_id="m1", item_name="Short", client="Phone")
    await play(db, 3, item_id="e1", item_name="Long", item_type="Episode", series_name="Long", client="TV", duration_seconds=36000)

    period = Period.last(30)
    for metric, first in (("plays", ("Movie", "Phone")), ("duration", ("Episode", "TV"))):
        libraries = await stats_db.get_most_active_libraries(db, EVERYONE, period, metric=metric)
        platforms = await stats_db.get_most_active_platforms(db, EVERYONE, period, metric=metric)
        assert (libraries[0]["item_type"], platforms[0]["client"]) == first
    cards = (await client.get("/api/stats-cards?metric=duration")).text
    assert '<span class="stat-list-value">10h</span>' in cards
    assert '<span class="stat-card-label">plays</span>' not in cards
    assert 'data-href="/libraries/Movie"' in cards


async def test_user_plays_by_type_have_a_duration(db):
    await play(db, 1, item_id="m1", item_name="Prey")
    [movies] = await stats_db.get_user_plays_by_type(db, "u1", Period.last(30))
    assert movies["total_duration"] == 3600


async def test_history_sorts_episodes_by_series(db):
    await play(db, 1, item_id="e2", item_name="Aardvark", item_type="Episode", series_name="Zoo", season_number=1, episode_number=2)
    await play(db, 2, item_id="e1", item_name="Zebra", item_type="Episode", series_name="Zoo", season_number=1, episode_number=1)
    await play(db, 3, item_id="m1", item_name="Middle")

    rows = await history_db.get_history(db, EVERYONE, sort_by="title", sort_order="asc")
    assert [row["item_id"] for row in rows] == ["m1", "e1", "e2"]


def test_platform_of_a_tv_with_its_own_name():
    def platform(app: str, device: str) -> str:
        return HistoryRecord(id=1, session_key="k", client=app, device_name=device).platform_name

    assert platform("Emby for LG", "Living room") == "webOS"
    assert platform("Emby for Samsung", "Kitchen") == "Tizen"
    assert platform("Emby", "LGwebOSTV") == "webOS"
    assert platform("Emby Web", "Helga") == "Web"
