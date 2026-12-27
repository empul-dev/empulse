"""Source Resolution chart: which format a file counts as."""

from empulse.db import stats as stats_db
from empulse.play_scope import EVERYONE
from tests.test_chart_transcode_reasons import PERIOD, play


async def resolutions(db, *sizes: tuple[int | None, int | None]) -> list[tuple[str, int]]:
    for width, height in sizes:
        await play(db, stream_info={"video": {"width": width, "height": height}})
    data = await stats_db.get_source_resolution_distribution(db, EVERYONE, PERIOD)
    return [(row["resolution"], row["plays"]) for row in data]


async def test_a_wide_movie_counts_as_the_format_it_was_cut_from(db):
    assert await resolutions(db, (3840, 1600), (3840, 2160), (3632, 1632), (1920, 800), (1280, 536)) == [
        ("4K", 3), ("1080p", 1), ("720p", 1)]


async def test_formats_of_equal_size_are_ordered_by_name(db):
    assert await resolutions(db, (1280, 720), (2560, 1440), (720, 576), (640, 352)) == [
        ("1440p", 1), ("480p", 1), ("720p", 1), ("Other", 1)]


async def test_plays_without_a_size_are_unknown(db):
    await play(db)
    assert await resolutions(db, (None, None)) == [("Unknown", 2)]


async def test_a_height_alone_is_enough(db):
    assert await resolutions(db, (None, 1080)) == [("1080p", 1)]
