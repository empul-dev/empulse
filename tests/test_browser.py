"""What only a browser shows: which requests the pages send. Skipped without Playwright, CI runs it as its own job.

    uv run --locked --extra dev --with playwright==1.60.0 pytest tests/test_browser.py tests/test_browser_diary.py
"""

import sys
from contextlib import contextmanager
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


@contextmanager
def open_page(context, base_url: str):
    """A page that must not have script errors."""
    page = context.new_page()
    page.set_default_timeout(10_000)
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    page.base = base_url
    try:
        yield page
    finally:
        page.close()
    assert not errors


@pytest.fixture
def page(site):
    with open_page(*site) as page:
        yield page


@pytest.fixture
def phone(site):
    context = site[0].browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    sign_in(context, site[1])
    with open_page(context, site[1]) as page:
        yield page
    context.close()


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
    page.locator(".nav-hamburger").wait_for()  # visible


def test_longer_entries_of_the_menu_go_behind_the_button(page):
    page.set_viewport_size({"width": 1400, "height": 800})
    page.goto(page.base, wait_until="networkidle")
    page.evaluate("document.querySelector('.nav-user-menu').style.width = '900px'; dispatchEvent(new Event('resize'))")
    assert page.locator(".nav-hamburger").is_hidden()  # the closed menu of the user takes no room
    page.evaluate("""() => {
        document.querySelector('.nav-user-menu').style.width = '';
        document.querySelectorAll('nav.container-fluid > ul:last-child a').forEach(a => { a.textContent += ' and more'; });
        dispatchEvent(new Event('resize'));
    }""")
    assert page.locator(".nav-hamburger").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") == 0


def test_the_language_can_be_chosen_in_the_user_menu(site):
    context = site[0].browser.new_context(locale="de-DE")
    sign_in(context, site[1])
    with open_page(context, site[1]) as page:
        page.goto(page.base, wait_until="networkidle")
        assert page.locator("nav a.active").inner_text() == "Dashboard"
        assert page.locator("nav a[href='/diary']").inner_text() == "Tagebuch"
        assert page.evaluate("[tn('Added %(num)s day ago', 'Added %(num)s days ago', 1), tn('Added %(num)s day ago', 'Added %(num)s days ago', 2)]") == [
            "Vor 1 Tag hinzugefügt", "Vor 2 Tagen hinzugefügt"]
        assert page.evaluate("empulseFormat.getDowLabels(true)") == ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        page.locator(".nav-user-btn").click()
        page.get_by_role("button", name="English").click()
        page.locator("html[lang=en]").wait_for()
        assert page.locator("nav a[href='/diary']").inner_text() == "Diary"
        assert page.evaluate("empulseFormat.getDowLabels()") == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    context.close()

