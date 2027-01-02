"""What only a browser shows: which requests the pages send. Skipped without Playwright, CI runs it as its own job.

    uv run --locked --extra dev --with playwright==1.60.0 pytest tests/test_browser.py tests/test_browser_diary.py
"""

import re
import sys
import time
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
        context = browser.new_context(locale="en-GB")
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
    context = site[0].browser.new_context(locale="en-GB", viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    sign_in(context, site[1])
    with open_page(context, site[1]) as page:
        yield page
    context.close()


def wait_until(page, expression: str, arg=None) -> None:
    """Playwright's own wait_for_function needs eval, which the pages forbid."""
    end = time.monotonic() + 10
    while not page.evaluate(expression, arg):
        assert time.monotonic() < end, f"Still not: {expression}"
        page.wait_for_timeout(30)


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


def test_language_and_formats_can_be_chosen_in_the_user_menu(site):
    context = site[0].browser.new_context(locale="en-US")
    sign_in(context, site[1])
    with open_page(context, site[1]) as page:
        page.goto(f"{page.base}/graphs", wait_until="networkidle")
        assert page.evaluate("empulseFormat.formatDate('2026-02-28')") == "02/28/2026"
        page.locator(".nav-user-btn").click()
        page.get_by_role("button", name="Language & formats").click()
        dialog = page.get_by_role("dialog", name="Language & formats")
        default = dialog.get_by_label("Date format").locator("option").first
        assert default.inner_text() == "Default (02/28/2026)"
        dialog.get_by_label("Language", exact=True).select_option(label="Deutsch")
        assert default.inner_text() == "Default (28.02.2026)"
        page.keyboard.press("Escape")
        assert page.evaluate("document.activeElement.className") == "nav-user-btn", "the entry of the menu is hidden again"
        page.locator(".nav-user-btn").click()
        page.get_by_role("button", name="Language & formats").click()
        assert dialog.get_by_label("Language", exact=True).input_value() == "", "what was not saved is gone"
        dialog.get_by_label("Language", exact=True).select_option(label="Deutsch")
        dialog.get_by_label("Date format").select_option(label="28/02/2026")
        dialog.get_by_role("button", name="Save").click()

        page.locator("html[lang=de]").wait_for()
        page.wait_for_load_state("networkidle")
        assert page.locator("nav a[href='/diary']").inner_text() == "Tagebuch"
        assert page.evaluate("[tn('Added %(num)s day ago', 'Added %(num)s days ago', 1), tn('Added %(num)s day ago', 'Added %(num)s days ago', 2)]") == [
            "Vor 1 Tag hinzugefügt", "Vor 2 Tagen hinzugefügt"]
        assert page.evaluate("empulseFormat.getDowLabels(true)") == ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        labels = page.evaluate("[...document.querySelectorAll('canvas')].flatMap(c => Chart.getChart(c)?.data.labels ?? []).map(String)")
        assert any(re.fullmatch(r"\d\d/\d\d", label) for label in labels) and "Mo" in {label[:2] for label in labels}
        page.goto(f"{page.base}/history", wait_until="networkidle")
        assert re.fullmatch(r"\d\d/\d\d/\d{4}", page.locator("td.col-date").first.inner_text())
        page.goto(f"{page.base}/users/u0/diary", wait_until="networkidle")
        assert re.search(r"(Mon|Diens|Mitt|Donners|Frei|Sams|Sonn)(tag|woch), \d+\. \w+ 20\d\d", page.locator("main").inner_text())
    context.close()


def test_a_failed_dialog_of_the_user_menu_does_not_reload_the_page(site):
    """That would lose what someone has typed. Only someone who is signed out gets the login page."""
    context = site[0].browser.new_context(locale="en-GB")
    sign_in(context, site[1])
    messages = []
    with open_page(context, site[1]) as page:
        page.on("dialog", lambda dialog: (messages.append(dialog.message), dialog.accept()))
        page.goto(f"{page.base}/settings")
        page.evaluate("window.notReloaded = true")

        def open_dialog():
            page.locator(".nav-user .nav-user-btn").click()
            page.locator(".nav-display-choice").click()

        for problem in (lambda route: route.fulfill(status=503), lambda route: route.abort()):
            page.route("**/api/display-choice", problem)
            with page.expect_event("dialog"):
                open_dialog()
            assert page.evaluate("window.notReloaded")
            assert messages.pop() == "Could not be loaded. Try again."
            page.unroute("**/api/display-choice")

        open_dialog()
        page.locator("#display-choice[open]").wait_for()
        page.locator("#display-choice [data-close]").click()
        context.clear_cookies()
        open_dialog()
        page.wait_for_url("**/login*")
    context.close()
    assert not messages


def test_charts_in_german_keep_their_colours(site):
    def charts(locale, path, names):
        context = site[0].browser.new_context(locale=locale)
        sign_in(context, site[1])
        with open_page(context, site[1]) as page:
            page.goto(f"{page.base}{path}", wait_until="networkidle")
            sets = page.evaluate("""[...document.querySelectorAll('canvas')].map(c => Chart.getChart(c)).filter(Boolean)
                .flatMap(chart => chart.data.datasets.map(set => [set.label, set.backgroundColor]))""")
        context.close()
        return [colour for name in names for label, colour in sets if label == name]

    for path, english, german in (
        ("/graphs", ("TV Shows", "Direct Play", "Video transcode"), ("Serien", "Direktwiedergabe", "Video-Transkodierung")),
        ("/transcoding", ("Video codec not supported", "Direct Play"), ("Video-Codec nicht unterstützt", "Direktwiedergabe")),
    ):
        colours = charts("en-GB", path, english)
        assert len(colours) >= len(english)
        assert charts("de-DE", path, german) == colours


def test_charts_name_the_devices_in_their_tooltips(page):
    page.goto(f"{page.base}/transcoding", wait_until="networkidle")
    lines = page.evaluate("""id => {
        const chart = Chart.getChart(id), sets = chart.data.datasets;
        const set = sets.findIndex(set => set.data.some(Boolean)), index = sets[set].data.findIndex(Boolean);
        chart.tooltip.setActiveElements([{datasetIndex: set, index}], {x: 0, y: 0});
        chart.update();
        return chart.tooltip.body[0].after;
    }""", "g-transcode-reasons")
    assert any(re.fullmatch(r"\w+ · (Living room|Bedroom|iPhone|Chrome|Apple TV|Kitchen): \d+", line) for line in lines)
    by_date = page.evaluate("""() => {
        const chart = Chart.getChart('g-stream-time'), set = chart.data.datasets.findIndex(set => set.kind === 'DirectPlay');
        const index = chart.data.datasets[set].data.findIndex(Boolean);
        chart.tooltip.setActiveElements([{datasetIndex: set, index}], {x: 0, y: 0});
        chart.update();
        return chart.tooltip.body[0].after;
    }""")
    assert by_date and all(re.fullmatch(r"\w+ · .+ · Emby .+: \d+", line) for line in by_date)


def part_of_chart(page, chart_id):
    """Where a part of the chart is on the screen, and how many plays it counts."""
    page.goto(f"{page.base}/transcoding", wait_until="networkidle")
    page.locator(f"#{chart_id}").scroll_into_view_if_needed()
    page.wait_for_timeout(600)  # the animation moves the bars
    return page.evaluate("""id => {
        const chart = Chart.getChart(id), set = chart.data.datasets.findIndex(set => set.data.some(Boolean));
        const index = chart.data.datasets[set].data.findIndex(Boolean), centre = chart.getDatasetMeta(set).data[index].getCenterPoint();
        return {position: {x: centre.x, y: centre.y}, plays: chart.data.datasets[set].data[index]};
    }""", chart_id)


@pytest.mark.parametrize("chart_id", ["g-transcode-reasons", "g-stream-time"])
def test_a_click_in_a_chart_opens_its_plays(page, chart_id):
    part = part_of_chart(page, chart_id)
    page.click(f"#{chart_id}", position=part["position"])
    page.wait_for_url("**/history?*")
    page.wait_for_load_state("networkidle")
    assert page.locator(".history-row").count() == part["plays"]

    chips = page.locator(".filter-chip").count()
    asked(page, "/api/history-table", lambda: page.locator(".filter-chip").first.click())
    page.reload(wait_until="networkidle")
    assert page.locator(".filter-chip").count() == chips - 1
    page.go_back(wait_until="networkidle")
    assert urlsplit(page.url).path == "/transcoding"


def test_the_first_tap_in_a_chart_only_shows_the_tooltip(phone):
    part = part_of_chart(phone, "g-stream-time")
    phone.tap("#g-stream-time", position=part["position"])
    phone.wait_for_timeout(500)
    assert urlsplit(phone.url).path == "/transcoding"
    assert phone.evaluate("Chart.getChart('g-stream-time').tooltip.opacity") > 0
    phone.tap("#g-stream-time", position=part["position"])
    phone.wait_for_url("**/history?*")


def test_a_tap_after_the_tooltip_was_closed_shows_it_again(phone):
    part = part_of_chart(phone, "g-stream-time")
    phone.tap("#g-stream-time", position=part["position"])
    phone.locator(".chart-title").last.tap()
    wait_until(phone, "() => !Chart.getChart('g-stream-time').tooltip.opacity")
    phone.tap("#g-stream-time", position=part["position"])
    phone.wait_for_timeout(500)
    assert urlsplit(phone.url).path == "/transcoding"


def test_a_tap_after_the_finger_left_the_bar_shows_the_tooltip_again(phone):
    chart = "g-transcode-reasons"
    part = part_of_chart(phone, chart)
    phone.tap(f"#{chart}", position=part["position"])
    box = phone.locator(f"#{chart}").bounding_box()
    x, y = box["x"] + part["position"]["x"], box["y"] + part["position"]["y"]
    area = phone.evaluate("id => { const {right, bottom} = Chart.getChart(id).chartArea; return {right, bottom}; }", chart)
    empty = box["x"] + area["right"] - 4, box["y"] + area["bottom"] - 4  # beside the shortest bar
    fingers = phone.context.new_cdp_session(phone)
    for kind, points in (("touchStart", [(x, y)]), ("touchMove", [(x, y + 8)]), ("touchMove", [empty]), ("touchEnd", [])):
        fingers.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y} for x, y in points]})
    wait_until(phone, "id => !Chart.getChart(id).tooltip.getActiveElements().length", chart)
    phone.tap(f"#{chart}", position=part["position"])
    phone.wait_for_timeout(500)
    assert urlsplit(phone.url).path == "/transcoding"


def test_a_long_name_of_a_device_does_not_hide_its_plays(phone):
    def with_long_names(route):
        answer = route.fetch()
        rows = answer.json()
        for row in rows:
            for device in row["devices"]:
                device["name"] = "The Samsung Galaxy Tab S9 Ultra of Maximilian"
        route.fulfill(response=answer, json=rows)

    phone.route("**/api/charts/plays-by-stream-type?*", with_long_names)
    part = part_of_chart(phone, "g-stream-time")
    phone.tap("#g-stream-time", position=part["position"])
    wait_until(phone, "() => Chart.getChart('g-stream-time').tooltip.opacity === 1")
    width, available, lines = phone.evaluate("""() => {
        const chart = Chart.getChart('g-stream-time');
        return [chart.tooltip.width, chart.width, chart.tooltip.body[0].after];
    }""")
    assert width <= available
    assert lines and all(re.fullmatch(r"\w+ · The Samsung .*…: \d+", line) for line in lines)


def test_the_tooltip_tells_what_the_next_tap_or_click_does(site):
    """Also on a computer that has both a touchscreen and a mouse."""
    context = site[0].browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 800}, has_touch=True)
    sign_in(context, site[1])
    footer = "() => Chart.getChart('g-stream-time').tooltip.footer[0]"
    with open_page(context, site[1]) as page:
        part = part_of_chart(page, "g-stream-time")
        page.hover("#g-stream-time", position=part["position"])
        wait_until(page, f"() => ({footer})() === 'Click to see the plays'")
        page.mouse.move(0, 0)
        wait_until(page, "() => !Chart.getChart('g-stream-time').tooltip.opacity")
        page.tap("#g-stream-time", position=part["position"])
        wait_until(page, f"() => ({footer})() === 'Tap again to see the plays'")
        assert urlsplit(page.url).path == "/transcoding"
    context.close()


@pytest.mark.parametrize("chart_id, next_bar, next_part", [
    ("g-transcode-reasons", "ArrowDown", "ArrowRight"), ("g-stream-time", "ArrowRight", "ArrowUp")])
def test_the_keyboard_reaches_every_part_of_a_chart(page, chart_id, next_bar, next_part):
    part_of_chart(page, chart_id)
    every = page.evaluate("""id => Chart.getChart(id).data.datasets.flatMap(
        (set, number) => set.data.flatMap((plays, index) => plays ? [`${number}|${index}`] : [])).sort()""", chart_id)
    chosen = """id => {
        const chart = Chart.getChart(id), [part] = chart.tooltip.getActiveElements();
        return part && [`${part.datasetIndex}|${part.index}`, chart.data.datasets[part.datasetIndex].data[part.index]];
    }"""
    opposite = {"ArrowRight": "ArrowLeft", "ArrowUp": "ArrowDown"}[next_part]

    page.keyboard.press("Tab")  # so that the focus counts as one of the keyboard
    page.locator(f"#{chart_id}").focus()
    found, bar = {}, None
    while page.evaluate(chosen, chart_id)[0].split("|")[1] != bar:
        for key in (opposite, next_part):
            last = None
            while (now := page.evaluate(chosen, chart_id)) != last:
                found[now[0]], last = now[1], now
                page.keyboard.press(key)
        bar = now[0].split("|")[1]
        page.keyboard.press(next_bar)
    assert sorted(found) == every

    spoken = page.locator("#chart-part").inner_text()
    assert "Enter" in spoken and re.search(r": \d", spoken)
    plays = page.evaluate(chosen, chart_id)[1]
    page.keyboard.press("Enter")
    page.wait_for_url("**/history?*")
    page.wait_for_load_state("networkidle")
    assert page.locator(".history-row").count() == min(plays, 50)


def test_leaving_a_chart_with_the_keyboard_closes_its_tooltip(page):
    part_of_chart(page, "g-stream-time")
    page.keyboard.press("Tab")
    page.locator("#g-stream-time").focus()
    wait_until(page, "() => Chart.getChart('g-stream-time').tooltip.opacity === 1")
    page.mouse.move(5, 5)  # must not keep it open
    page.keyboard.press("Shift+Tab")
    wait_until(page, "() => !Chart.getChart('g-stream-time').tooltip.opacity")
    assert page.locator("#chart-part").inner_text() == ""


def test_the_first_tap_after_the_keyboard_only_shows_the_tooltip(phone):
    part = part_of_chart(phone, "g-stream-time")
    phone.keyboard.press("Tab")
    phone.locator("#g-transcode-reasons").focus()
    wait_until(phone, "() => Chart.getChart('g-transcode-reasons').tooltip.opacity === 1")
    phone.locator("#g-stream-time").scroll_into_view_if_needed()
    phone.tap("#g-stream-time", position=part["position"])
    phone.wait_for_timeout(500)
    assert urlsplit(phone.url).path == "/transcoding"
    assert phone.evaluate("Chart.getChart('g-transcode-reasons').tooltip.opacity") == 0


def test_another_stream_kind_stays_after_a_reload(page):
    page.goto(f"{page.base}/history?stream_kind=DirectPlay&counted=1", wait_until="networkidle")
    asked(page, "/api/history-table", lambda: page.select_option("[name=stream_kind]", ""))
    page.wait_for_load_state("networkidle")
    page.reload(wait_until="networkidle")
    assert page.input_value("[name=stream_kind]") == ""
    assert page.locator(".filter-chip").count() == 1


def test_links_to_further_pages_do_not_grow(page):
    page.goto(f"{page.base}/history?counted=1", wait_until="networkidle")
    for number in (2, 3, 4):
        with page.expect_response(lambda answer: f"page={number}&" in answer.url) as answer:
            page.locator(".history-pagination a").last.click()
        assert answer.value.url.count("counted=") == 1
        page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("path, field", [("/transcoding", "#transcoding-days"), ("/graphs", "#graph-days")])
def test_the_period_of_the_charts_is_still_chosen_after_going_back(page, path, field):
    page.goto(f"{page.base}{path}", wait_until="networkidle")
    page.click(".preset-btn[data-days='90']")
    page.wait_for_load_state("networkidle")
    page.goto(f"{page.base}/history", wait_until="networkidle")
    with page.expect_request(lambda request: "/api/charts/" in request.url and "days=90" in request.url):
        page.go_back()
    page.wait_for_load_state("networkidle")
    assert page.input_value(field) == "90"


def test_a_review_without_names_has_each_text_in_its_own_language(site):
    """The page is German, the video English."""
    context = site[0].browser.new_context(locale="de-DE")
    sign_in(context, site[1])

    def without_names(route):
        answer = route.fetch()
        review = answer.json() | {"username": ""}
        for movie in review["movie_wall"]:
            movie["title"] = ""
        if review["movie_fact"]:
            review["movie_fact"]["movie"] = ""
        route.fulfill(json=review)

    with open_page(context, site[1]) as page:
        page.route("**/api/users/u0/review?*", without_names)
        page.add_init_script("""window.drawn = []; const draw = CanvasRenderingContext2D.prototype.fillText;
            CanvasRenderingContext2D.prototype.fillText = function (text) { drawn.push(text); return draw.apply(this, arguments); };""")
        page.goto(f"{page.base}/users/u0/review")
        page.locator("#review-canvas[aria-label*='von Unbekannt']").wait_for()
        page.evaluate("drawn.length = 0")
        page.locator("#review-lang").select_option("en")
        wait_until(page, "drawn.includes('Unknown')")
        assert "Unbekannt" not in page.evaluate("drawn")
        assert "Unbekannt" in page.locator("#review-titles-list").text_content()
    context.close()
