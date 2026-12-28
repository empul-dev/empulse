import httpx
import pytest

from empulse import database
from empulse.emby.models import EmbyStoredItem
from empulse.emby.server import KnownServer
from empulse.db import history as history_db, series as series_db, stats as stats_db
from empulse.period import Period
from empulse.series_identity import SeriesIdentitySync
from empulse.web import router as router_mod
from empulse.play_scope import EVERYONE
from tests.test_web import client  # noqa: F401

MIN = 60 * 10_000_000
RUNTIME = 30 * MIN + 1234567  # an exact runtime, as read from a file


def series(name="Right", series_id="s1"):
    return {"Id": series_id, "Name": name, "Type": "Series"}


def episode(item_id="e1", name="Pilot", series_id="s1", runtime=RUNTIME):
    return {"Id": item_id, "Name": name, "Type": "Episode", "SeriesId": series_id, "RunTimeTicks": runtime}


class FakeEmby:
    def __init__(self, *items, prefix="", may_be_copy=False):
        self.items, self.asked, self.is_down = items, [], False
        self.known, self.may_be_copy = KnownServer(1, prefix), lambda: may_be_copy

    def owns(self, item_id):
        return self.known.strip_prefix(item_id) is not None

    async def get_stored_items(self, item_type):
        return [EmbyStoredItem.model_validate(i) for i in self.items if i["Type"] == item_type]

    async def get_items_by_id(self, ids, item_type):
        if self.is_down:
            raise httpx.ConnectError("down")
        self.asked.append((item_type, ids))
        return [i for i in self.items if i["Id"] in ids and i["Type"] == item_type]


async def add_play(db, item_id="e1", series_name="Wrong", day=1, **fields):
    await history_db.insert_history(db, {
        "session_key": "k", "user_id": "u1", "user_name": "Alice", "item_id": item_id,
        "item_name": "Pilot", "item_type": "Episode", "series_name": series_name, "series_id": "s1",
        "runtime_ticks": RUNTIME, "duration_seconds": 1800,
        "started_at": f"2026-01-{day:02d}T20:00:00+00:00", "stopped_at": f"2026-01-{day:02d}T20:30:00+00:00",
        **fields,
    })


async def sync(db, *items):
    return await SeriesIdentitySync([FakeEmby(*items)], lambda: db).sync()


async def names(db):
    return [r["series_name"] for r in await history_db.get_history(db, EVERYONE, sort_order="asc")]


@pytest.fixture
def period(monkeypatch):
    monkeypatch.setattr(Period, "bounds", property(lambda self: ("2026-01-01", "2026-02-01")))
    return Period.last(30, "UTC")


# --- Sync ---


async def test_earlier_plays_follow_without_touching_history(db):
    await add_play(db)
    await add_play(db, "deleted", day=2)  # one episode is proof for the whole series
    await add_play(db, "e2", "Right", day=3)
    before = [tuple(r) for r in await db.execute_fetchall("SELECT * FROM history")]
    assert await sync(db, series(), episode()) == 1
    assert await sync(db, series(), episode()) == 0  # nothing left to write
    assert await names(db) == ["Right"] * 3
    assert [tuple(r) for r in await db.execute_fetchall("SELECT * FROM history")] == before


@pytest.mark.parametrize("now", [
    episode(runtime=RUNTIME + 1),
    episode(series_id="s2"),
    episode(item_id="e2"),
    episode(runtime=None),
])
async def test_series_without_proof_keeps_its_name(db, now):
    await add_play(db)
    assert await sync(db, series(), now) == 0
    assert await names(db) == ["Wrong"]


@pytest.mark.parametrize("title, expected", [("pilot", "Right"), ("Other", "Wrong"), ("", "Wrong")])
async def test_whole_minutes_also_need_the_episode_title(db, title, expected):
    await add_play(db, runtime_ticks=30 * MIN)
    await sync(db, series(), episode(name=title, runtime=30 * MIN))
    assert await names(db) == [expected]


async def test_two_series_played_under_one_id_stay_apart(db):
    await add_play(db, series_name="Other server's", runtime_ticks=RUNTIME + 5)
    await add_play(db, day=2)
    await sync(db, series(), episode())
    assert await names(db) == ["Other server's", "Right"]


async def test_name_stays_when_emby_lost_or_reused_the_id(db):
    await add_play(db)
    await sync(db, series(), episode())
    assert await sync(db) == 0
    assert await sync(db, series("Unrelated"), episode(runtime=RUNTIME + 9)) == 0
    assert await names(db) == ["Right"]


async def test_renamed_twice_follows_without_the_first_file(db):
    await add_play(db, "e1", "First")
    await sync(db, series("Second"), episode("e1"))
    await add_play(db, "e2", "Second", day=2)
    await sync(db, series("Third"), episode("e2"))
    assert await names(db) == ["Third", "Third"]


async def test_renamed_back(db):
    await add_play(db, "e1", "First")
    await sync(db, series("Second"), episode("e1"))
    await add_play(db, "e1", "Second", day=2)
    await sync(db, series("First"), episode("e1"))
    assert await names(db) == ["First", "First"]
    assert await series_db.get_renamed(db) == {("s1", "Second"): "First"}


async def test_unavailable_emby_changes_nothing(db):
    await add_play(db)
    await sync(db, series(), episode())

    class Down:
        async def get_items_by_id(self, ids, item_type):
            raise httpx.ConnectError("down")

    with pytest.raises(httpx.ConnectError):
        await SeriesIdentitySync([Down()], lambda: db).sync()
    assert await names(db) == ["Right"]


async def test_series_missing_on_a_possible_copy_are_not_gone(db):
    await add_play(db, series_name="Show", series_id="s0")
    await sync(db, series("Show", "s1"))
    found = {("s0", "Show"): "s1"}
    assert await series_db.get_current_ids(db) == found
    await SeriesIdentitySync([FakeEmby(series("Show", "s9"), may_be_copy=True)], lambda: db).sync()
    assert await series_db.get_current_ids(db) == found


async def test_episodes_are_only_requested_for_renamed_series(db):
    await add_play(db, series_name="Right")
    emby = FakeEmby(series(), episode())
    await SeriesIdentitySync([emby], lambda: db).sync()
    assert emby.asked == [("Series", ["s1"]), ("Episode", [])]


async def test_series_counts_once_on_two_servers_under_its_current_name(db, period):
    await add_play(db, series_name="Right")
    await add_play(db, "s2-e1", "Wrong", day=2, series_id="s2-s1", user_id="s2-u1")
    north, south = FakeEmby(series(), episode()), FakeEmby(series(series_id="s2-s1"), episode("s2-e1", series_id="s2-s1"), prefix="s2-")
    sync = SeriesIdentitySync([north, south], lambda: db)
    south.is_down = True
    assert await sync.sync() == 0
    south.is_down = False
    assert await sync.sync() == 1
    south.is_down = True
    north.items = [series("New"), episode()]  # the others go on, and the known name of the one that is down stays
    assert await sync.sync() == 1
    assert await names(db) == ["New", "Right"]
    north.items = [series(), episode()]
    await sync.sync()
    [show] = await stats_db.get_most_watched_shows(db, EVERYONE, period)
    assert (show["series_name"], show["plays"], show["users"]) == ("Right", 2, 2)


# --- Readers ---


async def test_statistics_count_the_series_once(db, period):
    await add_play(db)
    await add_play(db, "e2", "Right", day=2)
    # The series that really has the wrong name must keep its plays
    await add_play(db, "x1", "Wrong", day=3, series_id="s9")
    await sync(db, series(), episode(), series("Wrong", "s9"))
    expected = {("Right", "s1", 2), ("Wrong", "s9", 1)}
    for shows in (await stats_db.get_most_watched_shows(db, EVERYONE, period), await stats_db.get_most_popular_shows(db, EVERYONE, period)):
        assert {(s["series_name"], s["poster_id"], s["plays"]) for s in shows} == expected
    for shows in (
        await stats_db.get_library_top_items(db, EVERYONE, "Episode", period),
        await stats_db.get_user_most_watched(db, EVERYONE, "u1", period),
    ):
        assert {(s["title"], s["poster_id"], s["plays"]) for s in shows} == expected
    assert (await stats_db.get_series_stats(db, EVERYONE, "Right"))["all_time"]["plays"] == 2
    assert await history_db.get_history_count(db, EVERYONE, search="Right") == 2


async def test_view_has_every_history_column(db):
    history = [r["name"] for r in await db.execute_fetchall("PRAGMA table_info(history)")]
    view = [r["name"] for r in await db.execute_fetchall("PRAGMA table_info(current_history)")]
    assert view == history
    await database._migrate(db)
    assert [r["name"] for r in await db.execute_fetchall("PRAGMA table_info(current_history)")] == history


@pytest.mark.parametrize("item_id", ["s1", "e1"])
@pytest.mark.parametrize("down", [False, True])
async def test_old_link_shows_the_current_name_and_all_plays(client, monkeypatch, item_id, down):  # noqa: F811
    monkeypatch.setattr(router_mod.settings, "emby_api_key", "key")

    class Emby:
        async def get_item(self, wanted):
            if down:
                raise httpx.ConnectError("down")
            return {"s1": series(), "e1": episode()}.get(wanted, {})

    client._test_app.state.emby_client = Emby()
    db = client._test_db
    await add_play(db)
    await add_play(db, "e2", "Right", day=2)
    await sync(db, series(), episode())
    r = await client.get(f"/item/{item_id}?type=series&name=Wrong")
    assert 'accent">Right</h1>' in r.text
    assert "Wrong" not in r.text
    assert '<span class="stat-big accent">2</span>' in r.text
