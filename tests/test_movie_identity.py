import asyncio

import httpx
import pytest

from empulse import identity_sync
from empulse.db import history as history_db, movies as movies_db, stats as stats_db
from empulse.emby.cache import get_catalog
from empulse.emby.client import EmbyClient, IncompleteAnswerError
from empulse.emby.server import DuplicateServerError, EmbyServer, KnownServer
from empulse.movie_identity import MovieIdentitySync, resolve_identities
from empulse.period import Period
from empulse.series_identity import SeriesIdentitySync
from empulse.web import router as router_mod
from empulse.play_scope import EVERYONE
from tests.test_web import client  # noqa: F401

MIN = 60 * 10_000_000


def movie(item_id, name="Film", year=2020, runtime=100, **providers):
    return {"Id": item_id, "Name": name, "Type": "Movie", "ProductionYear": year,
            "RunTimeTicks": runtime * MIN, "ProviderIds": providers}


def played(item_id, name="Film", year=2020, runtime=100):
    return {"item_id": item_id, "item_name": name, "year": year, "runtime_ticks": runtime * MIN}


class Syncs:
    """Runs syncs one after another, each starting from what the last one stored."""

    def __init__(self):
        self.table = {}

    def run(self, plays, library, is_gone=lambda item_id: True):
        self.table = {row.pk: row for row in resolve_identities(plays, library, self.table, is_gone)}
        return self

    def key(self, item_id, name="Film", year=2020):
        row = self.table.get((item_id, name or "", year or 0))
        return row and row.movie_key

    def link(self, item_id, name="Film", year=2020):
        return self.table[(item_id, name, year)].link_id


@pytest.fixture
def syncs():
    return Syncs()


# --- Matching by provider ID ---


def test_versions_share_the_tmdb_id(syncs):
    syncs.run([], [movie("1", Tmdb="5"), movie("2", name="Film 4K", TMDB="5"), movie("3", Tmdb="6")])
    assert syncs.key("1") == syncs.key("2", "Film 4K") == "tmdb:5"
    assert syncs.key("3") == "tmdb:6"


def test_imdb_id_joins_the_version_that_has_both(syncs):
    syncs.run([], [movie("1", Imdb="tt1"), movie("2", Imdb="tt1", Tmdb="5"), movie("3", Imdb="tt9")])
    assert (syncs.key("1"), syncs.key("2"), syncs.key("3")) == ("tmdb:5", "tmdb:5", "imdb:tt9")


def test_imdb_connection_outlives_the_version_that_had_both(syncs):
    syncs.run([], [movie("1", Imdb="tt1"), movie("2", Imdb="tt1", Tmdb="5")])
    syncs.run([played("2")], [movie("1", Imdb="tt1")])
    assert syncs.key("1") == syncs.key("2") == "tmdb:5"
    assert syncs.link("2") == "1"


def test_contradicting_imdb_connection_is_not_used(syncs):
    syncs.run([], [movie("1", Imdb="tt1"), movie("2", Imdb="tt1", Tmdb="5"), movie("3", Imdb="tt1", Tmdb="6")])
    assert syncs.key("1") == "imdb:tt1"


@pytest.mark.parametrize("providers", [{}, {"Tmdb": ""}, {"Tmdb": "0"}, {"Tmdb": None}])
def test_movies_without_provider_id_stay_apart(syncs, providers):
    syncs.run([], [movie("1", **providers), movie("2", **providers)])
    assert (syncs.key("1"), syncs.key("2")) == ("item:1", "item:2")


def test_provider_ids_missing_for_a_while_change_nothing(syncs):
    syncs.run([], [movie("1", Tmdb="5")]).run([], [movie("1")])
    assert syncs.key("1") == "tmdb:5"


@pytest.mark.parametrize("incomplete", [
    movie("1", year=None),
    movie("1", Imdb="tt1"),
    movie("1", Tmdb="5"),
])
def test_incomplete_refresh_does_not_split_the_versions(syncs, incomplete):
    full = [movie("1", Tmdb="5", Imdb="tt1"), movie("2", Imdb="tt1")]
    syncs.run([played("1")], full).run([played("1")], [incomplete, full[1]])
    assert syncs.key("1") == syncs.key("2") == "tmdb:5"
    assert syncs.key("1", year=incomplete["ProductionYear"]) == "tmdb:5"


@pytest.mark.parametrize("wrong_match", [{"Tmdb": "7"}, {}])
def test_corrected_title_and_year_keep_the_old_plays(syncs, wrong_match):
    file = {"RunTimeTicks": 100 * MIN + 1234567}
    play = played("1", name="Wrong", year=1999) | {"runtime_ticks": file["RunTimeTicks"]}
    syncs.run([play], [movie("1", name="Wrong", year=1999, **wrong_match) | file])
    syncs.run([play], [movie("1", Tmdb="5") | file, movie("2", name="Wrong", year=1999, Tmdb="7")])
    assert syncs.key("1", "Wrong", 1999) == syncs.key("1") == "tmdb:5"


@pytest.mark.parametrize("library, expected", [
    ([], None),  # not known, so it stays on its own
    ([movie("2", year=1999, runtime=80, Tmdb="7")], "tmdb:7"),
])
def test_corrected_movie_does_not_claim_plays_of_its_old_title(syncs, library, expected):
    file = {"RunTimeTicks": 100 * MIN + 1234567}
    corrected = played("1", year=1999) | {"runtime_ticks": file["RunTimeTicks"]}
    gone = played("8", year=1999, runtime=80)
    for _ in range(3):
        syncs.run([corrected, gone], [movie("1", year=2019, Tmdb="5") | file, *library])
        assert syncs.key("1", year=1999) == "tmdb:5"
        assert syncs.key("8", year=1999) == expected


def test_corrected_movie_keeps_its_plays_after_it_is_gone(syncs):
    file = {"RunTimeTicks": 100 * MIN + 1234567}
    play = played("1", year=1999) | {"runtime_ticks": file["RunTimeTicks"]}
    syncs.run([play], [movie("1", year=2019, Tmdb="5") | file])
    syncs.run([play], [movie("2", year=2019, Tmdb="5")])
    assert (syncs.key("1", year=1999), syncs.link("1", year=1999)) == ("tmdb:5", "2")


def test_corrected_metadata_replaces_the_match(syncs):
    syncs.run([played("1"), played("9")], [movie("1", Tmdb="5")])
    assert syncs.key("9") == "tmdb:5"
    syncs.run([played("1")], [movie("1", Tmdb="6")])
    assert syncs.key("1") == "tmdb:6"


# --- IDs that are gone from Emby ---


def test_gone_id_matches_title_and_year(syncs):
    syncs.run([played("9", name="film ")], [movie("1", Tmdb="5"), movie("2", Tmdb="5")])
    assert syncs.key("9", "film ") == "tmdb:5"
    assert syncs.link("9", "film ") in ("1", "2")


def test_gone_id_can_match_a_movie_without_provider_id(syncs):
    assert syncs.run([played("9")], [movie("1")]).key("9") == "item:1"


@pytest.mark.parametrize("play, library", [
    (played("9"), [movie("1", Tmdb="5"), movie("2", Tmdb="6")]),  # remake in the same year
    (played("9"), [movie("1", Tmdb="5"), movie("2")]),  # unidentified one could be either
    (played("9", year=2019), [movie("1", Tmdb="5")]),
    (played("9", year=None), [movie("1", year=None, Tmdb="5")]),
    (played("9", name="Other"), [movie("1", Tmdb="5")]),
    (played("9", name=None), [movie("1", Tmdb="5")]),
])
def test_gone_id_without_clear_match_is_left_alone(syncs, play, library):
    assert syncs.run([play], library).key("9", play["item_name"], play["year"]) is None


def test_title_match_ends_when_it_becomes_ambiguous(syncs):
    syncs.run([played("9")], [movie("1", Tmdb="5")])
    syncs.run([played("9")], [movie("1", Tmdb="5"), movie("2", Tmdb="6")])
    assert syncs.key("9") is None


def test_title_match_does_not_move_to_a_second_movie(syncs):
    syncs.run([played("9")], [movie("1", Tmdb="5"), movie("2", Tmdb="6")])
    syncs.run([played("9")], [movie("2", Tmdb="6")])
    assert syncs.key("9") is None


def test_title_match_ends_when_the_title_no_longer_fits(syncs):
    syncs.run([played("9")], [movie("1")])
    syncs.run([played("9")], [movie("1", name="Corrected", Tmdb="6")])
    assert syncs.key("9") is None


def test_gone_id_keeps_its_known_movie_over_the_title(syncs):
    syncs.run([], [movie("9", Tmdb="5")])
    syncs.run([played("9")], [movie("1", Tmdb="6"), movie("2", name="Renamed", Tmdb="5")])
    assert (syncs.key("9"), syncs.link("9")) == ("tmdb:5", "2")


def test_movie_gone_completely_keeps_what_was_known(syncs):
    syncs.run([], [movie("9", Tmdb="5")]).run([played("9")], [movie("1", name="Other", Tmdb="6")])
    assert (syncs.key("9"), syncs.link("9")) == ("tmdb:5", "9")


# --- IDs that now mean something else ---


@pytest.mark.parametrize("now", [
    movie("1", name="Something else", year=1999, runtime=80, Tmdb="7"),
    movie("1", year=1982, runtime=80, Tmdb="7"),  # same title, other year
    movie("1", name="Something else", runtime=100.5, Tmdb="7"),  # same year, similar length
    movie("1", name="Something else", year=1999, Tmdb="7"),  # length only known in minutes
])
def test_id_reused_for_another_movie_is_not_trusted(syncs, now):
    syncs.run([played("1")], [now])
    assert syncs.key("1") not in ("tmdb:7", "item:1", None)


def test_reused_id_still_finds_the_played_movie_by_title(syncs):
    syncs.run([played("1")], [movie("1", name="Something else", year=1999, Tmdb="7"), movie("2", Tmdb="5")])
    assert (syncs.key("1"), syncs.link("1")) == ("tmdb:5", "2")


def test_two_movies_played_under_one_id_stay_apart(syncs):
    syncs.run([played("1", name="Old", year=1990, runtime=90), played("1")], [movie("1", Tmdb="5")])
    assert syncs.key("1") == "tmdb:5"
    assert syncs.key("1", "Old", 1990) not in ("tmdb:5", None)


def test_two_unidentified_movies_stay_apart_after_their_id_is_gone(syncs):
    plays = [played("1", name="Old", year=1990, runtime=90), played("1")]
    syncs.run(plays, [movie("1")])
    old = syncs.key("1", "Old", 1990)
    syncs.run(plays, [movie("2", name="Other", Tmdb="6")])
    assert syncs.key("1", "Old", 1990) == old != "item:1"


@pytest.mark.parametrize("play", [
    played("1", name="Der Film"),  # renamed, same file
    played("1", year=2019),  # year corrected, same file
    played("1", runtime=130),  # file replaced
    played("1", year=None, runtime=130),
])
def test_changed_details_are_still_the_same_movie(syncs, play):
    syncs.run([play], [movie("1", Tmdb="5")])
    assert syncs.key("1", play["item_name"], play["year"]) == "tmdb:5"


# --- Several servers ---


def south_is_away(item_id):
    return not item_id.startswith("s2-")


def test_same_movie_on_two_servers_shares_its_key_and_links_to_its_own(syncs):
    syncs.run([], [movie("1", Tmdb="5"), movie("s2-1", name="Film (UK)", Tmdb="5"), movie("s2-2", Tmdb="6")])
    assert syncs.key("1") == syncs.key("s2-1", "Film (UK)") == "tmdb:5"
    assert syncs.key("s2-2") == "tmdb:6"
    assert (syncs.link("1"), syncs.link("s2-1", "Film (UK)")) == ("1", "s2-1")


def test_equal_titles_without_provider_id_stay_apart_on_two_servers(syncs):
    syncs.run([], [movie("1", Tmdb="5"), movie("s2-1")])
    assert (syncs.key("1"), syncs.key("s2-1")) == ("tmdb:5", "item:s2-1")


@pytest.mark.parametrize("providers", [{"Tmdb": "5", "Imdb": "tt1"}, {"Imdb": "tt1"}, {}])
def test_server_that_is_away_keeps_its_matches(syncs, providers):
    file = {"RunTimeTicks": 100 * MIN + 1234567}
    plays = [
        played("s2-1", name="Wrong", year=1999) | {"runtime_ticks": file["RunTimeTicks"]},  # corrected later
        played("s2-9"),  # imported again as s2-1
        played("8"),  # was only there for a while
    ]
    north = [movie("1", name="Else", Tmdb="7")]
    before = dict(syncs.run(plays, [*north, movie("s2-1", **providers) | file]).table)
    assert syncs.key("s2-1", "Wrong", 1999) == syncs.key("s2-9") == syncs.key("8") == syncs.key("s2-1")
    for _ in range(2):
        syncs.run(plays, north, is_gone=south_is_away)
        assert syncs.table == before


def test_titles_of_a_server_that_is_away_still_make_a_match_ambiguous(syncs):
    library = [movie("1", Tmdb="5"), movie("s2-1", Tmdb="6")]
    syncs.run([played("9")], library).run([played("9")], library[:1], is_gone=south_is_away)
    assert syncs.key("9") is None


def test_play_not_matched_before_its_server_went_away_is_left_alone(syncs):
    north = [movie("1", Tmdb="5")]
    assert syncs.run([played("s2-9")], north, is_gone=south_is_away).key("s2-9") is None
    assert syncs.run([played("s2-9")], [*north, movie("s2-9", Tmdb="8")]).key("s2-9") == "tmdb:8"


def test_title_match_stays_while_its_server_is_away(syncs):
    syncs.run([played("s2-9")], [movie("s2-1", Tmdb="5")])
    syncs.run([played("s2-9")], [movie("1", Tmdb="6")], is_gone=south_is_away)
    assert syncs.key("s2-9") == "tmdb:5"
    syncs.run([played("s2-9")], [movie("1", Tmdb="6"), movie("s2-1", Tmdb="5")])
    assert syncs.key("s2-9") is None


def test_plays_of_a_reused_id_stay_apart_while_its_server_is_away(syncs):
    plays = [played("s2-1", name="Old", year=1990)]
    before = dict(syncs.run(plays, [movie("s2-1", name="New", Tmdb="5")]).table)
    assert syncs.run(plays, [movie("1", Tmdb="6")], is_gone=south_is_away).key("s2-1", "Old", 1990) == "item:s2-1:Old:1990"
    assert before.items() <= syncs.table.items()
    # Then the new movie goes too, and only the played one is left to be missed
    syncs.run(plays, [movie("1", Tmdb="6")])
    before = dict(syncs.table)
    assert syncs.run(plays, [movie("1", Tmdb="6")], is_gone=south_is_away).table == before


def test_match_follows_its_movie_while_its_server_is_away(syncs):
    syncs.run([played("s2-9")], [movie("1")])
    assert syncs.key("s2-9") == "item:1"
    syncs.run([played("s2-9")], [movie("1", Tmdb="5")], is_gone=south_is_away)
    assert syncs.key("s2-9") == syncs.key("1") == "tmdb:5"


@pytest.mark.parametrize("now", [
    [movie("1", name="Other")],  # the ID belongs to another movie
    [movie("2", Tmdb="6")],  # another movie with this title
    [movie("1", name="Other"), movie("2", Tmdb="6")],
])
def test_match_does_not_move_to_another_movie_while_its_server_is_away(syncs, now):
    syncs.run([played("s2-9")], [movie("1")])
    for _ in range(2):
        syncs.run([played("s2-9")], now, is_gone=south_is_away)
        others = {row.movie_key for row in syncs.table.values() if row.item_id != "s2-9"}
        assert syncs.key("s2-9") not in others


def test_reused_id_keeps_the_match_of_its_old_plays_while_its_server_is_away(syncs):
    plays = [played("s2-1", name="Old", year=1990)]
    old = movie("1", name="Old", year=1990, Tmdb="7")
    syncs.run(plays, [old, movie("s2-1", name="New", Tmdb="5")])
    syncs.run(plays, [old, movie("2", name="Old", year=1990, Tmdb="8")], is_gone=south_is_away)
    assert syncs.key("s2-1", "Old", 1990) == "tmdb:7"


@pytest.mark.parametrize("providers", [{"Tmdb": "5"}, {}])
def test_play_under_a_new_title_waits_for_its_server(syncs, providers):
    north = [movie("1", name="Else", Tmdb="9")]
    syncs.run([], [*north, movie("s2-1", **providers)])
    play = played("s2-1", name="Else")
    syncs.run([play], north, is_gone=south_is_away)
    assert syncs.key("s2-1", "Else") not in ("tmdb:9", syncs.key("s2-1"), None)
    syncs.run([play], [*north, movie("s2-1", name="Else", **providers)])
    assert syncs.key("s2-1", "Else") == ("tmdb:5" if providers else "item:s2-1")


def test_link_leads_to_a_connected_server_and_back(syncs):
    library = [movie("1", Tmdb="5"), movie("s2-1", Tmdb="5")]
    syncs.run([played("s2-9")], library)
    assert (syncs.link("s2-1"), syncs.link("s2-9")) == ("s2-1", "s2-1")
    syncs.run([played("s2-9")], library[:1], is_gone=south_is_away)
    assert (syncs.link("s2-1"), syncs.link("s2-9")) == ("1", "1")
    syncs.run([played("s2-9")], library)
    assert (syncs.link("s2-1"), syncs.link("s2-9")) == ("s2-1", "s2-1")


# --- Sync ---


class FakeEmby:
    def __init__(self, library, unlisted=(), prefix="", may_be_copy=False):
        self.library, self.unlisted, self.asked = library, unlisted, None
        self.may_be_copy = lambda: may_be_copy
        self.owns = lambda item_id: KnownServer(1, prefix).strip_prefix(item_id) is not None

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
    sync = MovieIdentitySync([FakeEmby([movie("1", Tmdb="5"), movie("2", Tmdb="5")])], lambda: db)
    assert await sync.sync() == 3
    assert await sync.sync() == 0  # nothing left to write
    assert await history_rows(db) == before
    assert (await stats_db.get_item_stats(db, EVERYONE, "1"))["all_time"] == {"plays": 3, "duration": 10800}


async def test_alternate_version_missing_from_the_listing_is_looked_up(db):
    await add_play(db, "2")
    emby = FakeEmby([movie("1", Tmdb="5")], unlisted=[movie("2", Tmdb="5")])
    await MovieIdentitySync([emby], lambda: db).sync()
    assert emby.asked == ["2"]
    assert await movies_db.find_movie(db, EVERYONE, "2") == ("tmdb:5", "2")


@pytest.mark.parametrize("library", [None, []])
async def test_unavailable_or_empty_library_changes_nothing(db, library):
    await add_play(db, "9")
    await MovieIdentitySync([FakeEmby([movie("1", Tmdb="5")])], lambda: db).sync()
    before = await movies_db.get_identities(db)
    sync = MovieIdentitySync([FakeEmby(library)], lambda: db)
    if library is None:
        with pytest.raises(httpx.ConnectError):
            await sync.sync()
    else:
        assert await sync.sync() == 0
    assert await movies_db.get_identities(db) == before


async def test_sync_asks_every_server_and_leaves_one_that_is_down_as_it_was(db, period):
    await add_play(db, "1")
    await add_play(db, "s2-1", day=2, user="s2-u1")
    await add_play(db, "s2-7", day=3, user="s2-u1", item_name="Alone", year=2001)
    north = FakeEmby([movie("1", Tmdb="5")])
    south = FakeEmby([movie("s2-1", Tmdb="5"), movie("s2-7", name="Alone", year=2001)], prefix="s2-")
    sync = MovieIdentitySync([north, south], lambda: db)
    await sync.sync()
    [film, alone] = await stats_db.get_most_watched_movies(db, EVERYONE, period)
    assert (film["item_id"], film["plays"], film["users"]) == ("s2-1", 2, 2)
    for library in (None, []):  # down, or still starting
        south.library = library
        await sync.sync()
        [film, again] = await stats_db.get_most_watched_movies(db, EVERYONE, period)
        assert (film["item_id"], film["plays"]) == ("1", 2)
        assert again == alone


async def delays_of(sync, monkeypatch, south, answers):
    """How long *sync* waits after each round. *answers* are the libraries of *south*, or its errors."""
    delays = []
    answers = iter(answers)
    south.library = next(answers)

    async def sleep(delay):
        delays.append(delay)
        south.library = next(answers, asyncio.CancelledError)
        if south.library is asyncio.CancelledError:
            raise asyncio.CancelledError

    monkeypatch.setattr(identity_sync.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await sync.run()
    return delays


class Failing(FakeEmby):
    async def get_all_movies(self):
        if isinstance(self.library, Exception):
            raise self.library
        return self.library

    async def get_items_by_id(self, ids, item_type):
        await self.get_all_movies()
        return []


DOWN = httpx.ConnectError("down")


@pytest.mark.parametrize("sync_class", [MovieIdentitySync, SeriesIdentitySync])
async def test_sync_is_repeated_soon_after_an_outage_but_not_forever(db, monkeypatch, sync_class):
    south = Failing(None, prefix="s2-")
    sync = sync_class([Failing([movie("1")]), south], lambda: db)
    answers = [DOWN, [movie("s2-1")], *[DOWN] * 6]
    assert await delays_of(sync, monkeypatch, south, answers) == [300, 3600, 300, 600, 1200, 2400, 3600, 3600]


@pytest.mark.parametrize("answer, expected", [
    (DuplicateServerError("twin"), 3600),  # only a change of the config helps
    ([], 300),  # still starting
])
async def test_wait_for_a_refused_or_starting_server(db, monkeypatch, answer, expected):
    south = Failing(None, prefix="s2-")
    sync = MovieIdentitySync([Failing([movie("1")]), south], lambda: db)
    assert await delays_of(sync, monkeypatch, south, [answer]) == [expected]


async def test_movies_missing_on_a_possible_copy_are_not_gone(db):
    await add_play(db, "1")
    await MovieIdentitySync([FakeEmby([movie("1"), movie("2", name="Other")])], lambda: db).sync()
    copy = FakeEmby([movie("2", name="Other")], may_be_copy=True)
    await MovieIdentitySync([FakeEmby(None), copy], lambda: db).sync()
    row = (await movies_db.get_identities(db))["1", "Film", 2020]
    assert (row.movie_key, row.current) == ("item:1", 1)


async def test_client_pages_through_the_library_and_filters_ids():
    requests = []

    def answer(request):
        q = dict(request.url.params)
        requests.append(q)
        if "Ids" in q:
            return httpx.Response(200, json={"Items": [movie("7"), {"Id": "8", "Type": "Episode"}]})
        start, limit = int(q["StartIndex"]), int(q["Limit"])
        return httpx.Response(200, json={"Items": [movie(str(i)) for i in range(5)][start:start + limit]})

    emby = EmbyClient(EmbyServer("http://localhost:8096"))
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
        [FakeEmby([movie("1", Tmdb="5"), movie("2", Tmdb="5"), movie("30", name="Other", year=2021, Tmdb="6")])],
        lambda: db,
    ).sync()
    return db


@pytest.fixture
def period(monkeypatch):
    monkeypatch.setattr(Period, "bounds", property(lambda self: ("2026-01-01", "2026-02-01")))
    return Period.last(30, "UTC")


async def test_rankings_count_a_movie_once(grouped, period):
    watched = await stats_db.get_most_watched_movies(grouped, EVERYONE, period)
    assert [(m["item_id"], m["plays"], m["users"], m["total_duration"]) for m in watched] == [
        ("2", 3, 2, 10800), ("30", 2, 1, 7200)]
    popular = await stats_db.get_most_popular_movies(grouped, EVERYONE, period)
    assert [(m["item_id"], m["users"], m["plays"]) for m in popular] == [("2", 2, 3), ("30", 1, 2)]
    top = await stats_db.get_library_top_items(grouped, EVERYONE, "Movie", period)
    assert [(m["poster_id"], m["plays"]) for m in top] == [("2", 3), ("30", 2)]
    mine = await stats_db.get_user_most_watched(grouped, EVERYONE, "u1", period)
    assert {(m["title"], m["poster_id"], m["plays"]) for m in mine} == {("Film", "1", 2), ("Other", "30", 2)}
    assert (await stats_db.get_period_comparison(grouped, EVERYONE, period))["current"]["unique_items"] == 2


@pytest.mark.parametrize("item_id", ["1", "2", "9"])
async def test_every_version_shows_all_plays(grouped, item_id):
    assert (await stats_db.get_item_stats(grouped, EVERYONE, item_id))["all_time"]["plays"] == 3
    users = await stats_db.get_item_user_stats(grouped, EVERYONE, item_id)
    assert [(u["user_id"], u["plays"]) for u in users] == [("u1", 2), ("u2", 1)]


async def test_totals_do_not_change_by_grouping(grouped):
    assert await stats_db.get_total_plays(grouped, EVERYONE) == 5
    assert await stats_db.get_total_duration(grouped, EVERYONE) == 5 * 3600


async def test_movies_not_identified_yet_count_by_item_id(db, period):
    await add_play(db, "1")
    await add_play(db, "2")
    assert len(await stats_db.get_most_watched_movies(db, EVERYONE, period)) == 2
    assert (await stats_db.get_item_stats(db, EVERYONE, "1"))["all_time"]["plays"] == 1


async def test_series_and_music_are_not_affected(db, period):
    await add_play(db, "e1", item_type="Episode", item_name="Pilot", series_name="Show", series_id="s1")
    await add_play(db, "e2", item_type="Episode", item_name="Two", series_name="Show", series_id="s1")
    await add_play(db, "a1", item_type="Audio", item_name="Song")
    await add_play(db, "a2", item_type="Audio", item_name="Song")
    mine = await stats_db.get_user_most_watched(db, EVERYONE, "u1", period)
    assert {(m["title"], m["plays"]) for m in mine} == {("Show", 2), ("Song", 2)}
    assert next(m for m in mine if m["title"] == "Show")["poster_id"] == "s1"


async def test_plays_of_two_movies_under_one_id_are_counted_apart(db, period):
    await add_play(db, "1", item_name="Old", year=1990, runtime_ticks=90 * MIN)
    await add_play(db, "1", day=2)
    await MovieIdentitySync([FakeEmby([movie("1", Tmdb="5")])], lambda: db).sync()
    watched = await stats_db.get_most_watched_movies(db, EVERYONE, period)
    assert {(m["item_name"], m["plays"]) for m in watched} == {("Film", 1), ("Old", 1)}
    assert (await stats_db.get_item_stats(db, EVERYONE, "1"))["all_time"]["plays"] == 1


async def test_id_that_is_no_longer_a_movie_shows_its_own_plays(db):
    await MovieIdentitySync([FakeEmby([movie("5", Tmdb="5")])], lambda: db).sync()
    await MovieIdentitySync([FakeEmby([movie("1", name="Other", Tmdb="6")])], lambda: db).sync()
    await add_play(db, "5", item_type="Video", item_name="Clip")
    assert (await stats_db.get_item_stats(db, EVERYONE, "5"))["all_time"]["plays"] == 1


async def test_movie_never_played_shows_plays_of_its_other_version(db):
    await add_play(db, "1")
    await MovieIdentitySync([FakeEmby([movie("1", Tmdb="5"), movie("2", Tmdb="5")])], lambda: db).sync()
    assert (await stats_db.get_item_stats(db, EVERYONE, "2"))["all_time"]["plays"] == 1


# --- Item page ---


@pytest.fixture
async def reimported(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(router_mod.settings, "emby_api_key", "key")

    class Emby:
        down = False
        items = {"1": movie("1", Tmdb="5") | {"Overview": "Current overview"}}

        def owns(self, item_id):
            return True

        async def get_item(self, item_id):
            if self.down:
                raise httpx.ConnectError("down")
            return self.items.get(item_id, {})

    emby = Emby()
    client._test_app.state.emby_client = emby
    await add_play(client._test_db, "9")
    await MovieIdentitySync([FakeEmby([movie("1", Tmdb="5")])], lambda: client._test_db).sync()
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


@pytest.mark.parametrize("load", [
    lambda emby: emby.get_all_movies(page_size=2),
    lambda emby: emby.get_stored_items("Series"),
    lambda emby: get_catalog(emby, "", "", "Movie"),
])
async def test_a_server_that_repeats_a_page_is_not_asked_forever(monkeypatch, load):
    monkeypatch.setattr("empulse.emby.client.ITEMS_PAGE", 2)
    monkeypatch.setattr("empulse.emby.cache.CATALOG_PAGE_SIZE", 2)
    requests = []

    def answer(request):
        requests.append(request)
        assert len(requests) < 5
        return httpx.Response(200, json={"Items": [movie("1"), movie("2")]})

    emby = EmbyClient(EmbyServer("http://localhost:8096"))
    emby._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    with pytest.raises(IncompleteAnswerError):  # and not a part of the library, or the rest would count as deleted
        await load(emby)
