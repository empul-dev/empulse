import httpx
import pytest

from empulse.db import history as history_db, movies as movies_db, stats as stats_db
from empulse.emby.client import EmbyClient
from empulse.movie_identity import MovieIdentitySync, resolve_identities
from empulse.period import Period
from empulse.web import router as router_mod
from tests.test_web import client  # noqa: F401

MIN = 60 * 10_000_000


def movie(item_id, name="Film", year=2020, runtime=100, **providers):
    return {"Id": item_id, "Name": name, "Type": "Movie", "ProductionYear": year,
            "RunTimeTicks": runtime * MIN, "ProviderIds": providers}


def played(item_id, name="Film", year=2020, runtime=100):
    return {"item_id": item_id, "item_name": name, "year": year, "runtime_ticks": runtime * MIN}


def known(item_id, key, link_id=None, source="emby"):
    return {item_id: {"item_id": item_id, "movie_key": key, "link_id": link_id or item_id, "source": source}}


def resolve(plays, library, stored=None):
    return {i["item_id"]: (i["movie_key"], i["link_id"]) for i in resolve_identities(plays, library, stored or {})}


# --- Matching ---


def test_versions_share_the_tmdb_id():
    assert resolve([], [movie("1", Tmdb="5"), movie("2", name="Film 4K", TMDB="5")]) == {
        "1": ("tmdb:5", "1"), "2": ("tmdb:5", "2")}


def test_same_title_with_other_tmdb_id_stays_apart():
    found = resolve([], [movie("1", Tmdb="5"), movie("2", Tmdb="6")])
    assert found["1"][0] != found["2"][0]


def test_imdb_id_joins_the_version_that_has_both():
    found = resolve([], [movie("1", Imdb="tt1"), movie("2", Imdb="tt1", Tmdb="5"), movie("3", Imdb="tt9")])
    assert found == {"1": ("tmdb:5", "1"), "2": ("tmdb:5", "2"), "3": ("imdb:tt9", "3")}


@pytest.mark.parametrize("providers", [{}, {"Tmdb": ""}, {"Tmdb": "0"}, {"Tmdb": None}])
def test_movies_without_provider_id_stay_apart(providers):
    found = resolve([], [movie("1", **providers), movie("2", **providers)])
    assert found == {"1": ("item:1", "1"), "2": ("item:2", "2")}


def test_gone_id_matches_title_and_year():
    found = resolve([played("9", name="film ")], [movie("1", Tmdb="5"), movie("2", Tmdb="5")])
    assert found["9"] == ("tmdb:5", "2")


def test_gone_id_can_match_a_movie_without_provider_id():
    assert resolve([played("9")], [movie("1")])["9"] == ("item:1", "1")


@pytest.mark.parametrize("play, library", [
    (played("9"), [movie("1", Tmdb="5"), movie("2", Tmdb="6")]),  # remake in the same year
    (played("9"), [movie("1", Tmdb="5"), movie("2")]),  # unidentified one could be either
    (played("9", year=2019), [movie("1", Tmdb="5")]),
    (played("9", year=None), [movie("1", year=None, Tmdb="5")]),
    (played("9", name="Other"), [movie("1", Tmdb="5")]),
    (played("9", name=None), [movie("1", Tmdb="5")]),
])
def test_gone_id_without_clear_match_is_left_alone(play, library):
    assert "9" not in resolve([play], library)


def test_gone_id_keeps_its_known_movie_over_the_title():
    library = [movie("1", Tmdb="6"), movie("2", name="Renamed", Tmdb="5")]
    assert resolve([played("9")], library, known("9", "tmdb:5"))["9"] == ("tmdb:5", "2")


def test_movie_gone_completely_keeps_what_was_known():
    assert "9" not in resolve([played("9")], [movie("1", name="Other", Tmdb="6")], known("9", "tmdb:5"))


def test_corrected_metadata_replaces_the_match():
    stored = known("1", "tmdb:5") | known("9", "tmdb:5", "1", "title")
    assert resolve([played("9")], [movie("1", Tmdb="6")], stored) == {
        "1": ("tmdb:6", "1"), "9": ("tmdb:6", "1")}


def test_unchanged_identities_are_not_returned():
    stored = known("1", "tmdb:5") | known("2", "tmdb:5") | known("9", "tmdb:5", "1", "title")
    assert resolve([played("9")], [movie("1", Tmdb="5"), movie("2", Tmdb="5")], stored) == {}


def test_id_reused_by_another_server_is_not_trusted():
    library = [movie("1", name="Something else", year=1999, runtime=80, Tmdb="7")]
    assert resolve([played("1")], library) == {}


def test_renamed_movie_is_still_the_same():
    assert resolve([played("1", name="Der Film")], [movie("1", Tmdb="5")])["1"] == ("tmdb:5", "1")


# --- Sync ---


class FakeEmby:
    def __init__(self, library, unlisted=()):
        self.library, self.unlisted, self.asked = library, unlisted, None

    async def get_all_movies(self):
        if self.library is None:
            raise httpx.ConnectError("down")
        return list(self.library)

    async def get_movies_by_id(self, ids):
        self.asked = ids
        return [m for m in self.unlisted if m["Id"] in ids]


async def add_play(db, item_id, day=1, user="u1", minutes=60, **fields):
    await history_db.insert_history(db, {
        "session_key": "k", "user_id": user, "user_name": user, "item_id": item_id,
        "item_name": "Film", "item_type": "Movie", "year": 2020, "runtime_ticks": 100 * MIN,
        "started_at": f"2026-01-{day:02d}T20:00:00+00:00", "stopped_at": f"2026-01-{day:02d}T21:00:00+00:00",
        "duration_seconds": minutes * 60, **fields,
    })


async def history_rows(db):
    return [tuple(r) for r in await (await db.execute("SELECT * FROM history ORDER BY id")).fetchall()]


async def test_sync_groups_old_plays_without_touching_history(db):
    await add_play(db, "9")
    await add_play(db, "1", day=2)
    await add_play(db, "2", day=3, user="u2")
    before = await history_rows(db)
    sync = MovieIdentitySync(FakeEmby([movie("1", Tmdb="5"), movie("2", Tmdb="5")]), lambda: db)
    assert await sync.sync() == 3
    assert await sync.sync() == 0
    assert await history_rows(db) == before
    assert (await stats_db.get_item_stats(db, "1"))["all_time"] == {"plays": 3, "duration": 10800}


async def test_alternate_version_missing_from_the_listing_is_looked_up(db):
    await add_play(db, "2")
    emby = FakeEmby([movie("1", Tmdb="5")], unlisted=[movie("2", Tmdb="5")])
    await MovieIdentitySync(emby, lambda: db).sync()
    assert emby.asked == ["2"]
    assert (await movies_db.get_identities(db))["2"]["link_id"] == "2"


@pytest.mark.parametrize("library", [None, []])
async def test_unavailable_or_empty_library_changes_nothing(db, library):
    await add_play(db, "9")
    await MovieIdentitySync(FakeEmby([movie("1", Tmdb="5")]), lambda: db).sync()
    before = await movies_db.get_identities(db)
    sync = MovieIdentitySync(FakeEmby(library), lambda: db)
    if library is None:
        with pytest.raises(httpx.ConnectError):
            await sync.sync()
    else:
        assert await sync.sync() == 0
    assert await movies_db.get_identities(db) == before


async def test_client_pages_through_the_library_and_filters_ids():
    requests = []

    def answer(request):
        q = dict(request.url.params)
        requests.append(q)
        if "Ids" in q:
            return httpx.Response(200, json={"Items": [movie("7"), {"Id": "8", "Type": "Episode"}]})
        start, limit = int(q["StartIndex"]), int(q["Limit"])
        return httpx.Response(200, json={"Items": [movie(str(i)) for i in range(5)][start:start + limit]})

    emby = EmbyClient()
    emby._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    assert [m["Id"] for m in await emby.get_all_movies(page_size=2)] == ["0", "1", "2", "3", "4"]
    assert [m["Id"] for m in await emby.get_movies_by_id(["7", "8", "x,1"])] == ["7"]
    assert requests[-1]["Ids"] == "7,8"
    requests.clear()
    assert await emby.get_movies_by_id([]) == []
    assert requests == []


# --- Statistics ---


@pytest.fixture
async def grouped(db):
    """One movie played under three IDs, the oldest gone, and another movie played twice."""
    await add_play(db, "9", day=1)
    await add_play(db, "1", day=2)
    await add_play(db, "2", day=3, user="u2")
    await add_play(db, "9", day=4, minutes=5)  # too short to count
    for day in (5, 6):
        await add_play(db, "30", day=day, item_name="Other", year=2021)
    await MovieIdentitySync(
        FakeEmby([movie("1", Tmdb="5"), movie("2", Tmdb="5"), movie("30", name="Other", year=2021, Tmdb="6")]),
        lambda: db,
    ).sync()
    return db


@pytest.fixture
def period(monkeypatch):
    monkeypatch.setattr(Period, "bounds", property(lambda self: ("2026-01-01", "2026-02-01")))
    return Period.last(30, "UTC")


async def test_rankings_count_a_movie_once(grouped, period):
    watched = await stats_db.get_most_watched_movies(grouped, period)
    assert [(m["item_id"], m["plays"], m["users"], m["total_duration"]) for m in watched] == [
        ("2", 3, 2, 10800), ("30", 2, 1, 7200)]
    popular = await stats_db.get_most_popular_movies(grouped, period)
    assert [(m["item_id"], m["users"], m["plays"]) for m in popular] == [("2", 2, 3), ("30", 1, 2)]
    top = await stats_db.get_library_top_items(grouped, "Movie", period)
    assert [(m["poster_id"], m["plays"]) for m in top] == [("2", 3), ("30", 2)]
    mine = await stats_db.get_user_most_watched(grouped, "u1", period)
    assert {(m["title"], m["poster_id"], m["plays"]) for m in mine} == {("Film", "1", 2), ("Other", "30", 2)}
    assert (await stats_db.get_period_comparison(grouped, period))["current"]["unique_items"] == 2


@pytest.mark.parametrize("item_id", ["1", "2", "9"])
async def test_every_version_shows_all_plays(grouped, item_id):
    assert (await stats_db.get_item_stats(grouped, item_id))["all_time"]["plays"] == 3
    users = await stats_db.get_item_user_stats(grouped, item_id)
    assert [(u["user_id"], u["plays"]) for u in users] == [("u1", 2), ("u2", 1)]


async def test_totals_do_not_change_by_grouping(grouped):
    assert await stats_db.get_total_plays(grouped) == 5
    assert await stats_db.get_total_duration(grouped) == 5 * 3600


async def test_movies_not_identified_yet_count_by_item_id(db, period):
    await add_play(db, "1")
    await add_play(db, "2")
    assert len(await stats_db.get_most_watched_movies(db, period)) == 2
    assert (await stats_db.get_item_stats(db, "1"))["all_time"]["plays"] == 1


async def test_series_and_music_are_not_affected(db, period):
    await add_play(db, "e1", item_type="Episode", item_name="Pilot", series_name="Show", series_id="s1")
    await add_play(db, "e2", item_type="Episode", item_name="Two", series_name="Show", series_id="s1")
    await add_play(db, "a1", item_type="Audio", item_name="Song")
    await add_play(db, "a2", item_type="Audio", item_name="Song")
    mine = await stats_db.get_user_most_watched(db, "u1", period)
    assert {(m["title"], m["plays"]) for m in mine} == {("Show", 2), ("Song", 2)}
    assert next(m for m in mine if m["title"] == "Show")["poster_id"] == "s1"


# --- Item page ---


@pytest.fixture
async def reimported(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(router_mod.settings, "emby_api_key", "key")

    class Emby:
        down = False
        items = {"1": movie("1", Tmdb="5") | {"Overview": "Current overview"}}

        async def get_item(self, item_id):
            if self.down:
                raise httpx.ConnectError("down")
            return self.items.get(item_id, {})

    emby = Emby()
    client._test_app.state.emby_client = emby
    await add_play(client._test_db, "9")
    await MovieIdentitySync(FakeEmby([movie("1", Tmdb="5")]), lambda: client._test_db).sync()
    return client, emby


async def test_old_link_opens_the_current_movie(reimported):
    c, _ = reimported
    r = await c.get("/item/9")
    assert "Current overview" in r.text
    assert "/api/img/1?w=400" in r.text
    assert "item-notice" not in r.text


async def test_old_link_during_outage_says_unreachable(reimported):
    c, emby = reimported
    emby.down = True
    r = await c.get("/item/9")
    assert "Emby is currently unreachable." in r.text


async def test_old_link_of_a_movie_gone_completely_says_so(reimported):
    c, emby = reimported
    emby.items = {}
    r = await c.get("/item/9")
    assert "This item is no longer in Emby." in r.text
