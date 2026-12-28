"""What only a browser shows: which requests the pages send. Skipped without Playwright, CI runs it as its own job.

    uv run --locked --extra dev --with playwright==1.60.0 pytest tests/test_browser.py
"""

import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("playwright")
sys.path.insert(0, str(Path(__file__).parent.parent / "tools/screenshots"))

from demo import demo, sign_in  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    with demo(tmp_path_factory.mktemp("demo")) as (browser, base_url):
        context = browser.new_context()
        sign_in(context, base_url)
        yield context, base_url


@pytest.fixture
def page(site):
    context, base_url = site
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    page.base = base_url
    yield page
    page.close()
    assert not errors


def asked(page, path: str, action) -> dict[str, str]:
    """The parameters of the request that *action* leads to."""
    with page.expect_request(lambda request: urlsplit(request.url).path == path) as request:
        action()
    return {name: values[-1] for name, values in parse_qs(urlsplit(request.value.url).query).items()}


def test_cleanup_sends_the_chosen_time_with_every_choice(page):
    page.goto(f"{page.base}/cleanup", wait_until="networkidle")
    path = "/api/cleanup-table"
    assert asked(page, path, lambda: page.select_option("[name=unused_for]", "6"))["unused_for"] == "6"
    for plays in ("unknown", "", "unknown"):
        assert asked(page, path, lambda: page.select_option("[name=plays]", plays))["unused_for"] == "6"
        page.wait_for_load_state("networkidle")


def test_history_keeps_the_other_filters(page):
    page.goto(f"{page.base}/history", wait_until="networkidle")
    path = "/api/history-table"
    asked(page, path, lambda: page.click("[data-filter=item_type][data-value=Movie]"))
    page.wait_for_load_state("networkidle")
    asked(page, path, lambda: page.select_option("[name=user_id]", "u1"))
    page.wait_for_load_state("networkidle")
    sent = asked(page, path, lambda: page.fill("[name=search]", "a"))
    assert (sent["item_type"], sent["user_id"], sent["search"]) == ("Movie", "u1", "a")


@pytest.mark.parametrize("path", ["/", "/diary", "/users/u0/diary", "/history", "/graphs", "/users", "/libraries", "/cleanup", "/settings"])
def test_page_opens_without_script_errors(page, path):
    assert page.goto(page.base + path, wait_until="networkidle").ok


def stage(page) -> tuple[str, str]:
    """Day and title of the entry that is shown."""
    return page.inner_text(".diary-date"), page.inner_text(".diary h2")


def test_diary_opens_with_the_last_entry_and_follows_the_arrow_keys(page):
    with page.expect_response(lambda answer: answer.url.endswith("/api/users/u0/diary")) as answer:
        page.goto(f"{page.base}/users/u0/diary")
    diary = answer.value.json()

    def expected(entry):
        day = date.fromisoformat(entry["day"])
        return f"{day:%A}, {day.day} {day:%B %Y}", diary["titles"][entry["title"]]["name"]

    *_, before, last = diary["entries"]
    page.wait_for_selector(".diary h2")
    assert stage(page) == expected(last)
    page.keyboard.press("ArrowRight")  # there is nothing newer
    assert stage(page) == expected(last)
    page.keyboard.press("ArrowLeft")
    assert stage(page) == expected(before)
    page.keyboard.press("ArrowRight")
    assert stage(page) == expected(last)


def test_diary_lists_every_episode_and_how_far_an_unfinished_one_got(page):
    def episode(number, finished, stopped_at):
        return {"season": 1, "number": number, "name": f"Part {number}", "time": "20:15", "time_is_end": False, "finished": finished, "stopped_at": stopped_at}

    answer_with(page, [{"id": "101", "name": "Lost", "year": None, "type": "Series"}], [
        {"title": 0, "day": "2026-03-01", "time": "20:15", "time_is_end": False, "seconds": 5400, "finished": True, "stopped_at": None,
         "episodes": [episode(3, True, None), episode(None, False, 44.4), episode(5, False, 0)]}])
    assert [row.strip() for row in page.locator(".diary li").all_inner_texts()] == [
        "S1 E3 Part 3 20:15", "S1 Part None 20:15 · Stopped at 44%", "S1 E5 Part 5 20:15 · Not finished"]
    assert "1 h 30 min" in page.inner_text(".diary-text")


def test_diary_says_so_if_nothing_was_watched(page):
    answer_with(page, [], [])
    assert page.inner_text(".diary .empty-state") == "Nothing watched yet."


@pytest.mark.parametrize("item_id", [None, "no-such-title"])  # on a closed server, or gone from Emby
def test_diary_draws_a_placeholder_for_a_missing_poster(page, item_id):
    answer_with(page, [{"id": item_id, "name": "Heat", "year": 1995, "type": "Movie"}], [
        {"title": 0, "day": "2026-03-01", "time": "20:15", "time_is_end": True, "seconds": 6000, "finished": False, "stopped_at": 58.3, "episodes": []}])
    page.wait_for_selector(".diary-no-poster")
    assert page.inner_text(".diary-no-poster").split() == ["Heat", "1995"]
    assert page.locator(".diary img").count() == 0
    assert page.locator(".diary a").count() == (item_id is not None)
    assert "until 20:15" in page.inner_text(".diary-text")
    assert "Stopped at 58%" in page.inner_text(".diary-text")


def answer_with(page, titles, entries):
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": titles, "entries": entries}))
    page.goto(f"{page.base}/users/u0/diary", wait_until="networkidle")


@pytest.mark.parametrize("path", ["/history", "/users/u0/diary"])
def test_menu_does_not_overlap_the_name(page, path):
    """From just above the width at which it is behind a button, with a long user name."""
    page.set_viewport_size({"width": 1256, "height": 800})
    page.goto(page.base + path, wait_until="networkidle")
    page.evaluate("document.querySelector('.nav-user-btn').firstChild.textContent = 'Maximiliane Musterfrau'")
    boxes = [page.locator(f"nav.container-fluid > ul:{which}-child").bounding_box() for which in ("first", "last")]
    assert boxes[0]["x"] + boxes[0]["width"] <= boxes[1]["x"]
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0
    assert len({round(box["y"]) for box in page.locator("nav.container-fluid > ul:last-child > li > a").evaluate_all("links => links.map(a => a.getBoundingClientRect().toJSON())")}) == 1
    assert page.locator(".nav-hamburger").is_hidden()
    page.set_viewport_size({"width": 1255, "height": 800})
    assert page.locator(".nav-hamburger").is_visible()


def test_diary_fits_on_a_phone(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{page.base}/users/u0/diary", wait_until="networkidle")
    assert page.locator(".diary h2").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


@pytest.mark.parametrize("kind, link", [("Movie", "/item/7"), ("Episode", "/item/7"), ("Series", "/item/7?type=series&name=Lost")])
def test_diary_links_to_the_page_of_the_title(page, kind, link):
    answer_with(page, [{"id": "7", "name": "Lost", "year": None, "type": kind}], [
        {"title": 0, "day": "2026-03-01", "time": "20:15", "time_is_end": True, "seconds": 6000, "finished": True, "stopped_at": None, "episodes": []}])
    assert page.get_attribute(".diary a", "href") == link
