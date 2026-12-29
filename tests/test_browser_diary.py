"""The diary in a browser. Skipped without Playwright, see test_browser.py."""
# ruff: noqa: F811 (the fixtures)

import time
from datetime import date, timedelta
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")

from tests.test_browser import open_page, page, phone, sign_in, site  # noqa: E402, F401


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


def test_diary_in_german(site):
    context = site[0].browser.new_context(locale="de-DE")
    sign_in(context, site[1])
    movie = {"title": 1, "time": "20:15", "time_is_end": False, "seconds": 6000, "finished": True, "stopped_at": None, "episodes": []}
    episode = {"season": 1, "number": 3, "name": "Pilot", "time": "20:15", "time_is_end": True, "finished": False, "stopped_at": 44.4}
    with open_page(context, site[1]) as page:
        answer_with(page, [{"id": "101", "name": "Lost", "year": None, "type": "Series"}, {"id": "102", "name": "Heat", "year": 1995, "type": "Movie"}], [
            movie | {"day": "2026-03-01"}, movie | {"day": "2026-03-02"},
            movie | {"title": 0, "day": "2026-03-03", "finished": False, "episodes": [episode]}],
            seen=[{"id": "103", "name": "Alien", "year": 1979, "type": "Movie"}])
        assert page.inner_text(".diary-stage .diary-date") == "Dienstag, 3. März 2026"
        assert page.locator(".diary li").inner_text().strip() == "S1 E3 Pilot bis 20:15 · Bei 44% aufgehört"
        page.get_by_role("button", name="Kalender").click()
        page.locator(".diary-calendar h2").get_by_text("März").wait_for()
        assert page.inner_text(".diary-calendar h2") == "März 2026"
        assert page.inner_text(".diary-weekdays").split() == ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        assert page.inner_text(".diary-calendar .diary-sums") == "2 Filme · 5 h"
        page.get_by_role("button", name="Titel", exact=True).click()
        page.locator(".diary-titles h2").wait_for()
        assert page.inner_text(".diary-titles h2") == "3 Titel"
        cards = " ".join(page.locator(".diary-cards button").all_inner_texts())
        assert "Zweimal zu Ende gesehen · 3 h 20 min" in cards and "Laut Emby gesehen" in cards and "Nicht zu Ende gesehen" in cards
        page.get_by_role("button", name="Heat").click()
        page.locator(".diary-title").get_by_text("Zuerst").wait_for()
        text = page.inner_text(".diary-title")
        assert "Alle Titel" in text and "Zuerst" in text and "1. März 2026" in text
        page.get_by_label("Titel finden").fill("zzz")
        assert page.inner_text(".diary .empty-state") == "Nichts gefunden."
    context.close()


def test_diary_says_so_if_nothing_was_watched(page):
    answer_with(page, [], [])
    assert page.inner_text(".diary .empty-state") == "Nothing watched yet."


@pytest.mark.parametrize("item_id", [None, "no-such-title"])  # on a closed server, or gone from Emby
def test_diary_draws_a_placeholder_for_a_missing_poster(page, item_id):
    answer_with(page, [{"id": item_id, "name": "Heat", "year": 1995, "type": "Movie"}], [
        {"title": 0, "day": "2026-03-01", "time": "20:15", "time_is_end": True, "seconds": 6000, "finished": False, "stopped_at": 58.3, "episodes": []}])
    page.wait_for_selector(".diary-stage .diary-no-poster")
    assert page.inner_text(".diary-stage .diary-no-poster").split() == ["Heat", "1995"]
    assert page.locator(".diary img").count() == 0
    assert page.locator(".diary a").count() == (item_id is not None)
    assert "until 20:15" in page.inner_text(".diary-text")
    assert "Stopped at 58%" in page.inner_text(".diary-text")


def answer_with(page, titles, entries, seen=(), address=""):
    page.route("**/api/users/u0/diary/seen", lambda route: route.fulfill(json={"titles": list(seen)}))
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": titles, "entries": entries}))
    page.goto(f"{page.base}/users/u0/diary{address}", wait_until="networkidle")


def test_diary_fits_on_a_phone(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{page.base}/users/u0/diary", wait_until="networkidle")
    assert page.locator(".diary-stage h2").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


@pytest.mark.parametrize("kind, link", [("Movie", "/item/7"), ("Episode", "/item/7"), ("Series", "/item/7?type=series&name=Lost")])
def test_diary_links_to_the_page_of_the_title(page, kind, link):
    entry = series_entry(0, "2026-03-01", [(1, 1)]) if kind == "Series" else movie_entry(0, "2026-03-01")
    answer_with(page, [{"id": "7", "name": "Lost", "year": None, "type": kind}], [entry])
    assert page.get_attribute(".diary a", "href") == link


MOVIES = [{"id": None, "name": name, "year": 1990, "type": "Movie"} for name in ("Alien", "Brazil", "Casino", "Dune")]
SERIES = {"id": None, "name": "Lost", "year": None, "type": "Series"}


def movie_entry(title: int, day: str) -> dict:
    return {"title": title, "day": day, "time": "20:15", "time_is_end": False, "seconds": 6000, "finished": True, "stopped_at": None, "episodes": []}


def series_entry(title: int, day: str, numbers) -> dict:
    episodes = [{"season": season, "number": number, "name": f"Part {number}", "time": "20:15", "time_is_end": False, "finished": True, "stopped_at": None}
                for season, number in numbers]
    return movie_entry(title, day) | {"seconds": 2400 * len(episodes), "episodes": episodes}


def many_entries(count: int) -> list[dict]:
    """Two a day, the last ones on 30 June 2026."""
    return [movie_entry(n % 4, (date(2026, 6, 30) - timedelta(days=(count - 1 - n) // 2)).isoformat()) for n in range(count)]


def middle_of(box) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def wait_until(page, expression: str, arg=None) -> None:
    """Playwright's own wait_for_function needs eval, which the pages forbid."""
    end = time.monotonic() + 5
    while not page.evaluate(expression, arg):
        assert time.monotonic() < end, f"Still not: {expression}"
        page.wait_for_timeout(30)


def wait_for_day(page, text: str) -> None:
    wait_until(page, "text => document.querySelector('.diary-date').innerText === text", text)


def wait_until_middle(page) -> None:
    """The strip has come to rest with the entry of the stage in its middle."""
    wait_until(page, """() => {
        const at = document.querySelector('.diary-strip [aria-current]')?.getBoundingClientRect();
        return at && Math.abs(at.x + at.width / 2 - document.documentElement.clientWidth / 2) < 2;
    }""")


def test_strip_moves_with_mouse_wheel_click_and_keys(page):
    answer_with(page, MOVIES, [movie_entry(n, f"2026-0{n + 1}-11") for n in range(4)])
    assert stage(page) == ("Saturday, 11 April 2026", "Dune")  # the newest
    wait_until_middle(page)
    assert "Apr" in page.inner_text(".diary-strip [aria-current]")

    x, y = middle_of(page.locator(".diary-strip").bounding_box())
    apart = x - middle_of(page.get_by_role("button", name="Casino").bounding_box())[0]
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + apart / 2, y)
    page.mouse.move(x + apart, y)
    page.mouse.up()
    wait_for_day(page, "Wednesday, 11 March 2026")
    assert stage(page) == ("Wednesday, 11 March 2026", "Casino")
    page.mouse.wheel(0, -apart)
    wait_for_day(page, "Wednesday, 11 February 2026")
    wait_until_middle(page)
    page.get_by_role("button", name="Alien").click()
    assert stage(page) == ("Sunday, 11 January 2026", "Alien")
    wait_until_middle(page)
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    wait_until_middle(page)
    assert stage(page) == ("Wednesday, 11 March 2026", "Casino")


def test_strip_moves_with_a_finger(phone):
    answer_with(phone, MOVIES, many_entries(40))
    before = stage(phone)
    x, y = middle_of(phone.locator(".diary-strip").bounding_box())
    # One by one, because Chromium's own scroll gesture sends no moves on Linux
    touch = phone.context.new_cdp_session(phone)
    touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x - 60, "y": y}]})
    for moved in range(10, 201, 10):
        touch.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x - 60 + moved, "y": y}]})
        phone.wait_for_timeout(16)
    touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    wait_until(phone, "before => document.querySelector('.diary-date').innerText !== before", before[0])
    wait_until_middle(phone)


def test_strip_names_the_episodes_of_a_day(page):
    answer_with(page, [SERIES], [
        series_entry(0, "2026-03-01", [(2, 3), (2, 4), (2, 5)]), series_entry(0, "2026-03-02", [(1, 10), (2, 1)]),
        series_entry(0, "2026-03-03", [(0, None), (0, None)]), series_entry(0, "2026-03-04", [(2, 2), (2, 8)]), series_entry(0, "2026-03-05", [(None, None)])])
    names = page.locator(".diary-strip button").evaluate_all("all => all.map(x => x.getAttribute('aria-label'))")
    assert names == ["Lost, S2 E3–E5", "Lost, 2 episodes", "Lost, 2 episodes", "Lost, 2 episodes", "Lost"]


def test_strip_stays_small_with_a_large_diary(page):
    answer_with(page, MOVIES, many_entries(10_000))
    assert page.locator(".diary-strip button").count() < 100
    for _ in range(20):
        page.keyboard.press("ArrowLeft")
    assert stage(page)[0] == "Saturday, 20 June 2026"
    page.locator(".diary-strip").hover()
    page.mouse.wheel(0, -200_000)
    wait_until(page, "!document.querySelector('.diary-date').innerText.endsWith('2026')")
    wait_until_middle(page)
    assert page.locator(".diary-strip button").count() < 100


def test_poster_and_title_on_the_stage_keep_their_place(page):
    for size in ((1440, 900), (1280, 640), (390, 844), (320, 568), (844, 390), (700, 700)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        answer_with(page, [*MOVIES, SERIES, {"id": None, "name": "The very long title of a movie that nobody can remember " * 2, "year": 1990, "type": "Movie"}], [
            movie_entry(0, "2026-05-01"), series_entry(4, "2026-09-23", [(1, n) for n in range(1, 40)]), movie_entry(5, "2026-09-30"), movie_entry(1, "2026-10-01")])
        places = set()
        for _ in range(4):
            places.add(page.evaluate("""() => {
                const at = part => document.querySelector(part).getBoundingClientRect(), poster = at('.diary-stage .diary-poster'), title = at('.diary h2');
                return [poster.x, poster.y, poster.width, poster.height, title.x, title.y, at('.diary-strip').y].map(Math.round).join(' ');
            }"""))
            poster = page.locator(".diary-stage .diary-poster").bounding_box()
            assert poster["height"] > 150 and poster["width"] / poster["height"] == pytest.approx(2 / 3, abs=0.01)
            assert poster["y"] + poster["height"] <= page.locator(".diary-strip").bounding_box()["y"]
            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
            page.keyboard.press("ArrowLeft")
        assert len(places) == 1, places


def test_address_keeps_the_entry_but_not_the_way_to_it(page):
    page.goto(f"{page.base}/history")
    answer_with(page, MOVIES, many_entries(60))
    steps = page.evaluate("history.length")
    for _ in range(9):
        page.keyboard.press("ArrowLeft")
    here = stage(page)
    wait_until(page, "location.search.includes('2026-06-26.1')")  # the entry before has the same day
    page.reload(wait_until="networkidle")
    assert stage(page) == here
    wait_until_middle(page)
    assert page.evaluate("history.length") == steps
    page.goto(f"{page.base}/users/u0/diary?entry=2026-06-20.9", wait_until="networkidle")  # is not there any more
    assert stage(page)[0] == "Saturday, 20 June 2026"
    page.go_back()
    page.go_back()
    assert urlsplit(page.url).path == "/history"


def test_bar_of_weeks_leads_to_any_month(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, MOVIES, many_entries(1460))  # 1 July 2024 to 30 June 2026
    bar = page.get_by_role("slider", name="Weeks")
    assert bar.get_attribute("aria-valuetext") == "Tuesday, 30 June 2026, Dune"
    box = bar.bounding_box()
    y = middle_of(box)[1]

    page.mouse.click(box["x"] + box["width"] / 2, y)
    assert stage(page)[0].split()[2:] in (["June", "2025"], ["July", "2025"])
    wait_until_middle(page)
    page.mouse.move(box["x"] + box["width"] / 2, y)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 4, y, steps=5)
    assert stage(page)[0].split()[2:] in (["December", "2024"], ["January", "2025"])
    assert any(month in bar.inner_text() for month in ("Dec 2024", "Jan 2025"))
    page.mouse.move(box["x"] - 100, y - 200)  # still held
    assert stage(page)[0] == "Monday, 1 July 2024"
    page.mouse.move(box["x"] + box["width"] + 30, y)
    page.mouse.up()
    assert stage(page) == ("Tuesday, 30 June 2026", "Dune")
    page.mouse.move(box["x"], y)
    assert stage(page)[0] == "Tuesday, 30 June 2026"

    page.mouse.click(box["x"] + 5, y)
    page.mouse.click(box["x"] + box["width"] - 10, y)  # nothing lies over the end
    assert stage(page)[0].endswith("June 2026")


def test_every_turn_of_the_wheel_moves_the_strip(page):
    """However slow. One that is far enough for the next entry does not go beyond it."""
    answer_with(page, MOVIES, many_entries(40))
    page.locator(".diary-strip").hover()
    seen = [stage(page)]
    for step in (-10, -10, -80, 10):
        page.mouse.wheel(0, step)
        page.wait_for_timeout(300)
        wait_until_middle(page)
        seen.append(stage(page))
    days = [int(day.split()[1]) for day, _ in seen]
    assert days == [30, 30, 29, 29, 29] and [title for _, title in seen] == ["Dune", "Casino", "Brazil", "Alien", "Brazil"]


@pytest.mark.parametrize("entries", [1, 700, 10_000])  # a day, a year and almost 14 years
def test_names_in_the_bar_of_weeks_do_not_overlap(page, entries):
    for width in (1440, 390):
        page.set_viewport_size({"width": width, "height": 844})
        answer_with(page, MOVIES, many_entries(entries))
        names = page.locator(".diary-marks span").evaluate_all("all => all.map(x => x.getBoundingClientRect().toJSON())")
        assert all(left["right"] < right["left"] for left, right in zip(names, names[1:]))
        assert all(name["right"] <= width for name in names)
        assert names or entries == 1
        assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def test_filter_and_search_keep_the_place_in_time(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, [*MOVIES, SERIES], [
        movie_entry(0, "2026-01-05"), series_entry(4, "2026-02-05", [(1, 1)]), movie_entry(1, "2026-03-05"),
        series_entry(4, "2026-04-05", [(1, 2)]), movie_entry(2, "2026-05-05")])
    weeks = page.locator(".diary-weeks path").get_attribute("d")
    marks = page.locator(".diary-marks").inner_text()

    def in_strip():
        return page.locator(".diary-strip button").evaluate_all("all => all.map(x => x.getAttribute('aria-label'))")

    page.keyboard.press("ArrowLeft")
    page.get_by_role("button", name="Series", exact=True).click()
    assert stage(page) == ("Sunday, 5 April 2026", "Lost")  # matches, so it stays
    assert in_strip() == ["Lost, S1 E1", "Lost, S1 E2"]
    page.get_by_role("button", name="Movies", exact=True).click()
    assert stage(page) == ("Thursday, 5 March 2026", "Brazil")  # the closest earlier one
    wait_until_middle(page)
    page.keyboard.press("ArrowRight")
    assert stage(page)[1] == "Casino"

    search = page.get_by_role("searchbox", name="Find a title")
    search.fill("aLI")
    assert stage(page) == ("Monday, 5 January 2026", "Alien")
    search.press("ArrowLeft")  # moves in the text
    search.fill("lost")
    assert page.inner_text(".diary .empty-state") == "Nothing found."
    assert in_strip() == [] and page.locator(".diary-stage .diary-poster").count() == 0
    page.keyboard.press("ArrowLeft")
    box = page.locator(".diary-weeks").bounding_box()
    page.mouse.click(*middle_of(box))
    page.get_by_role("button", name="All", exact=True).click()
    assert stage(page) == ("Thursday, 5 February 2026", "Lost")  # there is nothing earlier than Alien, so the closest later one
    search.fill("")
    assert stage(page) == ("Thursday, 5 February 2026", "Lost") and len(in_strip()) == 5
    assert (page.locator(".diary-weeks path").get_attribute("d"), page.locator(".diary-marks").inner_text()) == (weeks, marks)
    assert page.locator(".diary-weeks").bounding_box() == box


def test_search_ignores_accents(page):
    answer_with(page, [{"id": None, "name": "Amélie", "year": 2001, "type": "Movie"}, *MOVIES], [movie_entry(0, "2026-01-05"), movie_entry(1, "2026-02-05")])
    page.fill(".diary input", " amelie ")
    assert stage(page)[1] == "Amélie"


def test_bar_of_weeks_follows_the_keys_of_a_slider(page):
    answer_with(page, MOVIES, [movie_entry(n % 4, day) for n, day in enumerate(
        ("2026-01-05", "2026-01-20", "2026-03-02", "2026-03-09", "2026-03-30", "2026-04-01"))])
    page.get_by_role("slider", name="Weeks").focus()
    seen = []
    for key in ("PageDown", "PageDown", "PageDown", "PageUp", "Home", "ArrowUp", "ArrowDown", "End"):
        page.keyboard.press(key)
        seen.append(page.get_by_role("slider").get_attribute("aria-valuetext").split(", ")[1])
    assert seen == ["30 March 2026", "20 January 2026", "20 January 2026", "2 March 2026",
                    "5 January 2026", "20 January 2026", "5 January 2026", "1 April 2026"]


def test_strip_can_be_grabbed_while_it_glides(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, MOVIES, many_entries(60))
    x, y = middle_of(page.locator(".diary-strip").bounding_box())
    page.mouse.click(x - 500, y)
    page.wait_for_timeout(60)
    page.mouse.down()
    page.wait_for_timeout(80)
    held = page.evaluate("document.querySelector('.diary-strip').scrollLeft")
    page.wait_for_timeout(250)
    assert page.evaluate("document.querySelector('.diary-strip').scrollLeft") == pytest.approx(held, abs=1)
    page.mouse.move(x - 492, y)
    assert abs(page.evaluate("document.querySelector('.diary-strip').scrollLeft") - held) < 10
    page.mouse.up()
    wait_until_middle(page)


def test_wheel_there_and_back_ends_where_it_began(page):
    answer_with(page, MOVIES, many_entries(40))
    for _ in range(5):
        page.keyboard.press("ArrowLeft")
    wait_until_middle(page)
    before = stage(page)
    page.locator(".diary-strip").hover()
    page.mouse.wheel(0, -200)
    page.wait_for_timeout(60)
    page.mouse.wheel(0, 200)
    page.wait_for_timeout(400)
    wait_until_middle(page)
    assert stage(page) == before


def test_large_posters_are_not_loaded_any_more_after_moving_on(page):
    waiting, cancelled = [], []
    page.on("requestfailed", lambda request: cancelled.append(request.url))

    def answer_image(route):
        if "w=600" in route.request.url:
            waiting.append(route.request.url)  # and never answer
        else:
            route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="2" height="3"/>')

    page.route("**/api/img/**", answer_image)
    titles = [title | {"id": f"10{n}"} for n, title in enumerate(MOVIES)]
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": titles, "entries": many_entries(4)}))
    page.goto(f"{page.base}/users/u0/diary")
    for _ in range(3):
        page.wait_for_timeout(300)
        page.keyboard.press("ArrowLeft")
    page.wait_for_timeout(300)
    assert len(waiting) == 4
    assert [url for url in cancelled if "w=600" in url] == waiting[:3]
    page.fill(".diary input", "nothing")
    page.wait_for_timeout(100)
    assert [url for url in cancelled if "w=600" in url] == waiting


def choose_view(page, name: str) -> None:
    page.get_by_role("button", name=name, exact=True).click()
    page.get_by_role("button", name=name, exact=True, pressed=True).wait_for()


def month_shown(page) -> str:
    return page.inner_text(".diary-calendar h2")


def posters_by_day(page) -> dict[str, list[str]]:
    """The titles on the days of the calendar."""
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.diary-day')].map(day =>
        [day.querySelector('time').innerText, [...day.querySelectorAll('button')].map(poster => poster.title)]).filter(day => day[1].length))""")


def test_calendar_shows_the_month_with_its_sums(page):
    """Finished movies and episodes only, but the hours of everything."""
    alone = {"id": None, "name": "Pilot", "year": None, "type": "Episode"}
    unfinished = {"finished": False, "stopped_at": 40}
    evening = series_entry(4, "2026-03-05", [(1, 1), (1, 2), (1, 3)])
    evening["episodes"][2] |= unfinished
    answer_with(page, [*MOVIES, SERIES, alone], [
        movie_entry(0, "2026-02-28"), movie_entry(0, "2026-03-01"), evening, movie_entry(1, "2026-03-05") | unfinished,
        movie_entry(2, "2026-03-06"), movie_entry(2, "2026-03-07"), movie_entry(5, "2026-03-31")])
    choose_view(page, "Calendar")
    assert month_shown(page) == "March 2026"
    assert posters_by_day(page) == {
        "1": ["Alien, 20:15"], "5": ["Lost, S1 E1–E3, 20:15", "Brazil, 20:15"], "6": ["Casino, 20:15"], "7": ["Casino, 20:15"], "31": ["Pilot, 20:15"]}
    assert page.locator(".diary-day").count() == 31
    # 5 times 100 minutes and 3 times 40
    assert page.inner_text(".diary-sums") == "3 movies · 3 episodes · 10 h"
    choose_view(page, "Movies")
    assert page.inner_text(".diary-sums") == "3 movies · 7 h"
    page.fill(".diary input", "Alien")
    assert page.inner_text(".diary-sums") == "1 movie · 2 h"
    page.fill(".diary input", "nothing")
    assert page.inner_text(".diary-calendar .empty-state") == "Nothing found."


def test_calendar_skips_empty_months_and_follows_the_bar_of_weeks(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, MOVIES, [movie_entry(0, "2025-01-05"), movie_entry(1, "2025-06-05"), movie_entry(2, "2025-06-20"), movie_entry(3, "2025-12-31")])
    choose_view(page, "Calendar")
    before, after = page.get_by_role("button", name="Previous month"), page.get_by_role("button", name="Next month")
    assert month_shown(page) == "December 2025" and after.is_disabled()
    before.click()
    assert month_shown(page) == "June 2025"
    before.click()
    assert month_shown(page) == "January 2025" and before.is_disabled()
    after.click()
    assert month_shown(page) == "June 2025" and after.is_enabled()
    box = page.get_by_role("slider", name="Weeks").bounding_box()
    page.mouse.move(box["x"] + box["width"] - 2, middle_of(box)[1])
    page.mouse.down()
    assert month_shown(page) == "December 2025"
    page.mouse.move(box["x"] + 2, middle_of(box)[1])
    page.mouse.up()
    assert month_shown(page) == "January 2025"
    page.keyboard.press("ArrowRight")
    assert month_shown(page) == "June 2025"
    assert page.get_attribute(".diary-day [aria-current]", "title") == "Brazil, 20:15"


@pytest.mark.parametrize("week_start, first, column", [("monday", "Mon", 6), ("sunday", "Sun", 0)])
def test_calendar_follows_the_display_settings(page, week_start, first, column):
    page.add_init_script(f"""Object.defineProperty(window, 'EMPULSE_DISPLAY', {{ set() {{}}, get: () => (
        {{ week_start: '{week_start}', time_format: '12h', date_format: 'MM/DD/YYYY' }}) }})""")
    answer_with(page, MOVIES, [movie_entry(0, "2026-03-01")])  # a Sunday
    choose_view(page, "Calendar")
    names = page.locator(".diary-weekdays span")
    assert names.first.inner_text() == first
    day = page.locator(".diary-day").first.bounding_box()
    assert day["x"] == pytest.approx(names.nth(column).bounding_box()["x"], abs=1)
    assert page.get_by_role("button", name="Sunday, March 1, 2026: Alien, 8:15 PM").is_visible()


def test_view_changes_keep_the_entry(page):
    answer_with(page, MOVIES, many_entries(200))
    for _ in range(3):
        page.keyboard.press("ArrowLeft")
    page.locator(".diary-strip").hover()
    page.mouse.wheel(0, -1500)
    page.wait_for_timeout(50)  # and while the strip still moves
    choose_view(page, "Calendar")
    page.wait_for_timeout(300)
    kept = page.get_attribute(".diary-day [aria-current]", "title").split(",")[0]
    day = page.inner_text(".diary-day:has([aria-current]) time")
    choose_view(page, "Timeline")
    wait_until_middle(page)
    assert stage(page)[0].split()[1] == day and stage(page)[1] == kept

    page.click(".diary-date button")
    assert page.inner_text(".diary-day:has([aria-current]) time") == day
    page.locator(".diary-day", has=page.get_by_text("10", exact=True)).get_by_role("button").first.click()
    wait_until_middle(page)
    assert stage(page)[0].split()[1] == "10"
    assert page.locator(".diary-calendar").is_hidden()


def test_view_is_a_step_in_the_browser_history(page):
    page.goto(f"{page.base}/history")
    answer_with(page, MOVIES, many_entries(200))
    steps = page.evaluate("history.length")
    page.keyboard.press("ArrowLeft")
    first = stage(page)
    choose_view(page, "Calendar")
    page.get_by_role("button", name="Previous month").click()
    page.get_by_role("button", name="Previous month").click()
    assert month_shown(page) == "April 2026"
    assert page.evaluate("history.length") == steps + 1
    wait_until(page, "location.search.includes('2026-04-30')")
    page.reload(wait_until="networkidle")
    assert month_shown(page) == "April 2026" and page.locator(".diary-stage").is_hidden()
    assert page.get_by_role("button", name="Calendar", exact=True).get_attribute("aria-pressed") == "true"
    choose_view(page, "Calendar")  # it is there already
    assert page.evaluate("history.length") == steps + 1
    page.go_back()
    page.locator(".diary-stage").wait_for()
    assert stage(page) == first
    wait_until_middle(page)
    page.go_forward()
    page.locator(".diary-calendar").wait_for()
    assert month_shown(page) == "April 2026"
    page.go_back()
    page.locator(".diary-stage").wait_for()
    page.go_back()
    page.wait_for_url("**/history")


def wait_for_flight(page) -> None:
    wait_until(page, "document.getAnimations().some(a => a.effect.pseudoElement?.includes('group(diary-'))")


def wait_for_landing(page) -> None:
    """Nothing can be clicked before. Without getAnimations(), which can crash Safari after a flight."""
    wait_until(page, "!document.documentElement.matches(':active-view-transition')")


def flights(page) -> dict[str, list[float]]:
    """The pictures that are flying at this moment, with their widths at the start and the end."""
    return page.evaluate("""() => Object.fromEntries(document.getAnimations().filter(a => a.effect.pseudoElement?.startsWith('::view-transition-group(diary-')).map(a => {
        const timing = a.effect.getComputedTiming(), widths = [0, timing.duration - 0.01].map(time => { a.pause(); a.currentTime = time; return parseFloat(getComputedStyle(document.documentElement, a.effect.pseudoElement).width); });
        a.play();
        return [a.effect.pseudoElement, widths];
    }))""")


def test_posters_fly_between_the_views(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    answer_with(page, MOVIES, many_entries(200))
    page.keyboard.press("ArrowLeft")
    wait_until_middle(page)
    large = page.locator(".diary-stage .diary-poster").bounding_box()["width"]
    page.click(".diary-date button")
    wait_for_flight(page)
    there = flights(page)
    small = page.locator(".diary-day [aria-current] .diary-poster").bounding_box()["width"]
    assert [pytest.approx(large, abs=2), pytest.approx(small, abs=2)] in there.values()  # that of the entry
    assert len(there) > 10  # and those of the strip
    wait_for_landing(page)
    page.locator(".diary-day [aria-current]").click()
    wait_for_flight(page)
    assert [pytest.approx(small, abs=2), pytest.approx(large, abs=2)] in flights(page).values()


@pytest.mark.parametrize("reason", ["unsupported", "reduced motion"])
def test_view_changes_at_once_without_animation(page, reason):
    if reason == "unsupported":
        page.add_init_script("delete Document.prototype.startViewTransition")
    else:
        page.emulate_media(reduced_motion="reduce")
    answer_with(page, MOVIES, many_entries(40))
    seen = page.evaluate("""() => ['.diary-date button', '.diary-day [aria-current]'].map(way => {
        document.querySelector(way).click();
        return [document.querySelector('.diary-calendar').offsetHeight > 0, document.querySelector('.diary-stage').offsetHeight > 0];
    })""")
    assert seen == [[True, False], [False, True]]


def test_frame_of_the_page_is_the_same_in_every_view(page):
    for size in ((1440, 900), (1280, 640), (900, 700), (390, 844), (320, 568), (844, 390)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        answer_with(page, MOVIES, many_entries(200))
        places = []
        for view, part in (("Titles", ".diary-title"), ("Timeline", ".diary-stage"), ("Titles", ".diary-titles"), ("Calendar", ".diary-calendar")):
            if part == ".diary-title":
                open_title(page, "Dune")
            else:
                choose_view(page, view)
            page.locator(part).wait_for()
            places.append(page.evaluate("""() => ['.diary h1', '.diary-controls', '.diary-controls input', '.diary-weeks', '.diary-pointer'].map(part =>
                JSON.stringify(document.querySelector(part).getBoundingClientRect()))"""))
            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
        assert len({tuple(place) for place in places}) == 1
        last = page.locator(".diary-day").last.bounding_box()
        assert last["height"] > 30 and last["y"] + last["height"] <= page.locator(".diary-weeks").bounding_box()["y"]


def boxes_of_day(page, day: int) -> tuple[dict, list[dict]]:
    cell = page.locator(".diary-day").nth(day - 1)
    return cell.bounding_box(), cell.locator(".diary-poster").evaluate_all("all => all.map(x => x.getBoundingClientRect().toJSON())")


@pytest.mark.parametrize("size", [(1920, 1080), (1440, 900), (1280, 640), (900, 1200), (900, 700)])
def test_posters_are_whole_and_overlap_from_three_on(page, size):
    counts = {1: 1, 2: 2, 3: 3, 4: 4, 5: 12}  # posters by day
    page.set_viewport_size({"width": size[0], "height": size[1]})
    answer_with(page, MOVIES, [movie_entry(n % 4, f"2026-03-{day:02}") for day, count in counts.items() for n in range(count)])
    choose_view(page, "Calendar")
    for day, count in counts.items():
        cell, posters = boxes_of_day(page, day)
        assert len(posters) == count
        for poster in posters:
            assert poster["width"] / poster["height"] == pytest.approx(2 / 3, abs=0.02) and poster["width"] > 25
            assert poster["left"] >= cell["x"] and poster["right"] <= cell["x"] + cell["width"]
            assert poster["top"] >= cell["y"] and poster["bottom"] <= cell["y"] + cell["height"]
        apart = [right["left"] - left["right"] for left, right in zip(posters, posters[1:])]
        assert all(gap < 0 for gap in apart) if count > 2 else all(gap > 0 for gap in apart)


def test_posters_fill_the_day_on_a_phone(phone):
    answer_with(phone, MOVIES, [movie_entry(0, "2026-03-01"), *(movie_entry(n, "2026-03-02") for n in range(3))])
    choose_view(phone, "Calendar")
    for day in (1, 2):
        cell, posters = boxes_of_day(phone, day)
        assert sum(poster["width"] for poster in posters) == pytest.approx(cell["width"], abs=4)
        assert all(poster["height"] == pytest.approx(cell["height"], abs=1) for poster in posters)
    phone.locator(".diary-day").first.get_by_role("button").tap()
    phone.locator(".diary-stage").wait_for()
    assert phone.inner_text(".diary h2") == "Alien"


def test_calendar_can_be_used_with_the_keyboard(page):
    answer_with(page, MOVIES, many_entries(200))
    page.locator(".diary-date button").focus()
    page.keyboard.press("Enter")
    wait_until(page, "document.activeElement.closest('.diary-day')")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    chosen = page.evaluate("document.activeElement.title")
    assert page.get_attribute(".diary-day [aria-current]", "title") == chosen
    assert page.locator(".diary-day button[tabindex='0']").count() == 1
    page.keyboard.press("Enter")
    page.locator(".diary-stage").wait_for()
    assert stage(page) == ("Monday, 29 June 2026", chosen.split(",")[0])


def views_open(page) -> list[bool]:
    return page.evaluate("['.diary-stage', '.diary-calendar'].map(part => document.querySelector(part).offsetHeight > 0)")


def test_address_has_the_view_also_if_the_entry_changes_at_the_same_time(page):
    """The view opens a moment after the click, once the browser has taken a picture of the old one."""
    answer_with(page, MOVIES, many_entries(40))
    page.evaluate("""() => {
        document.querySelector('[data-view=calendar]').click();
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    }""")
    page.wait_for_timeout(1000)
    assert "view=calendar" in page.url
    assert views_open(page) == [False, True]


def test_view_and_address_agree_after_quick_changes(page):
    answer_with(page, MOVIES, many_entries(40))
    steps = page.evaluate("history.length")
    page.evaluate("['calendar', 'calendar'].forEach(view => document.querySelector(`[data-view=${view}]`).click())")
    page.wait_for_timeout(700)
    assert page.evaluate("history.length") == steps + 1 and views_open(page) == [False, True]
    page.evaluate("['timeline', 'calendar', 'timeline'].forEach(view => document.querySelector(`[data-view=${view}]`).click())")
    page.wait_for_timeout(700)
    assert views_open(page) == [True, False] and "view=" not in page.url
    page.evaluate("() => { document.querySelector('[data-view=calendar]').click(); history.back(); }")
    page.wait_for_timeout(1000)
    assert views_open(page) == [True, False] and "view=" not in page.url


def test_back_leads_to_its_entry_also_while_nothing_matches(page):
    answer_with(page, MOVIES, many_entries(200))
    choose_view(page, "Calendar")
    page.get_by_role("button", name="Previous month").click()
    wait_until(page, "location.search.includes('2026-05-31')")
    page.fill(".diary input", "nothing")
    page.go_back()
    page.locator(".diary-stage").wait_for()
    page.fill(".diary input", "")
    assert stage(page)[0] == "Tuesday, 30 June 2026"


def test_strip_rests_while_it_is_hidden(page):
    answer_with(page, MOVIES, many_entries(40))
    choose_view(page, "Calendar")
    choose_view(page, "Timeline")
    wait_until_middle(page)
    wait_for_landing(page)
    page.mouse.move(*middle_of(page.locator(".diary-strip").bounding_box()))
    page.mouse.down()
    page.go_back()
    page.locator(".diary-calendar").wait_for()
    page.mouse.up()
    page.evaluate("() => { window.moves = 0; const old = Element.prototype.scrollTo; Element.prototype.scrollTo = function(...all) { window.moves++; return old.apply(this, all); }; }")
    page.wait_for_timeout(600)
    assert page.evaluate("window.moves") == 0


def test_focus_stays_on_the_page(page):
    answer_with(page, MOVIES, many_entries(200))
    page.locator(".diary-date button").focus()
    page.keyboard.press("Enter")
    wait_until(page, "document.activeElement.closest('.diary-day')")
    page.go_back()
    wait_until(page, "document.activeElement.closest('.diary-date')")


def test_previous_month_keeps_the_focus_at_the_first_month(page):
    """One press too many does not turn around."""
    answer_with(page, MOVIES, many_entries(200))
    choose_view(page, "Calendar")
    before = page.get_by_role("button", name="Previous month")
    before.focus()
    for _ in range(6):
        page.keyboard.press("Enter")
    assert month_shown(page) == "March 2026" and before.is_disabled()
    assert page.evaluate("document.activeElement.ariaLabel") == "Previous month"


def test_date_keeps_the_focus_while_the_arrow_keys_move(page):
    answer_with(page, MOVIES, many_entries(40))
    page.locator(".diary-date button").focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Enter")
    page.locator(".diary-calendar").wait_for()
    assert page.inner_text(".diary-day:has([aria-current]) time") == "29"


def test_address_follows_if_back_leads_to_an_entry_that_is_filtered_out(page):
    answer_with(page, [*MOVIES, SERIES], [series_entry(4, "2026-04-02", [(1, 1)]), movie_entry(0, "2026-06-05")])
    choose_view(page, "Calendar")
    choose_view(page, "Series")
    page.go_back()
    page.locator(".diary-stage").wait_for()
    assert stage(page)[1] == "Lost"
    wait_until(page, "location.search.includes('2026-04-02')")
    page.reload(wait_until="networkidle")
    assert stage(page)[1] == "Lost"


def test_current_poster_stands_out_among_those_of_its_day(page):
    answer_with(page, MOVIES, [movie_entry(n, "2026-03-02") for n in range(3)])
    choose_view(page, "Calendar")
    wait_for_landing(page)
    day, looks = page.locator(".diary-day").nth(1), []
    for _ in range(3):
        looks.append(day.screenshot(animations="disabled"))
        page.keyboard.press("ArrowLeft")
    assert len(set(looks)) == 3


def test_crowded_day_on_a_phone_has_three_posters_and_the_number_of_the_others(phone):
    titles = [{"id": None, "name": f"Movie {n}", "year": 1990, "type": "Movie"} for n in range(12)]
    answer_with(phone, titles, [*(movie_entry(n, "2026-03-01") for n in range(3)), *(movie_entry(n, "2026-03-02") for n in range(12)), movie_entry(0, "2026-03-03")])
    choose_view(phone, "Calendar")

    def shown():
        return [poster.split(",")[0] for poster in phone.locator(".diary-day").nth(1).locator(".diary-posters button:visible").evaluate_all("all => all.map(x => x.title)")]

    assert phone.locator(".diary-more:visible").all_inner_texts() == ["+9"]  # none for the day with three
    assert shown() == ["Movie 0", "Movie 1", "Movie 2"]
    cell, _ = boxes_of_day(phone, 2)
    more = phone.locator(".diary-more").bounding_box()
    assert more["width"] == pytest.approx(cell["width"], abs=1) and more["height"] >= 18
    phone.keyboard.press("ArrowLeft")  # the current one is always there
    assert shown() == ["Movie 0", "Movie 1", "Movie 11"]
    wait_for_landing(phone)
    phone.locator(".diary-more").tap()  # to the first one that is not shown
    phone.locator(".diary-stage").wait_for()
    assert stage(phone) == ("Mon, 2 Mar 2026", "Movie 2")
    choose_view(phone, "Calendar")
    phone.set_viewport_size({"width": 1200, "height": 800})
    assert len(shown()) == 12 and phone.locator(".diary-more").is_hidden()


def cards(page) -> list[list[str]]:
    """The lines of each card in Titles."""
    return [[line for line in card.split("\n") if line] for card in page.locator(".diary-cards button").evaluate_all(
        "all => all.map(card => [...card.querySelectorAll('.diary-card-text > *')].map(line => line.textContent).join('\\n'))")]


def card(page, name: str):
    return page.locator(".diary-cards button", has=page.get_by_text(name, exact=True)).first


UNFINISHED = {"finished": False, "stopped_at": 40}


def titles_of_every_kind() -> tuple[list[dict], list[dict]]:
    """Two series, of which one was never finished, a movie seen twice, one that was stopped and an episode without a series."""
    names = [("Lost", "Series"), ("Brazil", "Movie"), ("alien", "Movie"), ("Dark", "Series"), ("Pilot", "Episode")]
    titles = [{"id": None, "name": name, "year": 1990 if kind == "Movie" else None, "type": kind} for name, kind in names]
    dark = series_entry(3, "2026-04-02", [(1, None)]) | UNFINISHED
    dark["episodes"][0] |= UNFINISHED
    evening = series_entry(0, "2026-03-05", [(1, 1), (1, 2), (1, 3)])
    evening["episodes"][2] |= UNFINISHED
    return titles, [
        movie_entry(1, "2026-01-01"), evening, series_entry(0, "2026-03-20", [(2, 1)]), movie_entry(1, "2026-03-21"),
        dark, movie_entry(2, "2026-04-03") | UNFINISHED, movie_entry(4, "2026-04-04") | {"seconds": 1500}]


def test_titles_are_cards_with_last_date_number_and_hours(page):
    answer_with(page, *titles_of_every_kind())
    choose_view(page, "Titles")
    assert cards(page) == [
        ["Pilot", "4 Apr 2026", "Finished once · 25 min"], ["alien", "3 Apr 2026", "Stopped at 40% · 1 h 40 min"],
        ["Dark", "S1 Part None · 2 Apr 2026", "Not finished · 40 min"], ["Brazil", "21 Mar 2026", "Finished twice · 3 h 20 min"],
        ["Lost", "S2 E1 · 20 Mar 2026", "3 episodes · 2 h 40 min"]]
    assert page.inner_text(".diary-titles h2") == "5 titles"
    assert page.inner_text(".diary-titles .diary-sums") == "2 movies · 4 episodes · 9 h"


def test_titles_are_sorted_searched_and_filtered(page):
    answer_with(page, *titles_of_every_kind())
    choose_view(page, "Titles")

    def names():
        return [lines[0] for lines in cards(page)]

    choose_view(page, "Most time")
    assert names() == ["Brazil", "Lost", "alien", "Dark", "Pilot"]
    choose_view(page, "Name")
    assert names() == ["alien", "Brazil", "Dark", "Lost", "Pilot"]
    choose_view(page, "Series")
    assert names() == ["Dark", "Lost", "Pilot"]
    assert page.inner_text(".diary-titles .diary-sums") == "4 episodes · 4 h"
    page.fill(".diary input", "LOS")
    assert names() == ["Lost"] and page.inner_text(".diary-titles h2") == "1 title"
    page.fill(".diary input", "nothing")
    assert names() == [] and page.inner_text(".diary-titles .empty-state") == "Nothing found."
    page.fill(".diary input", "")
    choose_view(page, "All")
    choose_view(page, "Last watched")
    assert names() == ["Pilot", "alien", "Dark", "Brazil", "Lost"]


def lit_weeks(page) -> list[int]:
    """The weeks of the bar that are lit up, counted from the first one."""
    return page.evaluate("[...(document.querySelector('.diary-lit')?.getAttribute('d') || '').matchAll(/M(\\d+)/g)].map(week => +week[1])")


def test_card_lights_up_its_weeks(page):
    """1 January 2026 is a Thursday, so that weeks begin on 29 December."""
    answer_with(page, *titles_of_every_kind())
    choose_view(page, "Titles")
    wait_for_landing(page)
    assert lit_weeks(page) == []
    card(page, "Brazil").hover()
    assert lit_weeks(page) == [0, 11]
    page.locator(".diary h1").hover()
    assert lit_weeks(page) == []
    card(page, "Brazil").focus()
    assert lit_weeks(page) == [0, 11]
    page.keyboard.press("ArrowRight")  # to the next card
    assert lit_weeks(page) == [9, 11]
    page.keyboard.press("ArrowRight")
    assert "Lost" in page.evaluate("document.activeElement.innerText")
    choose_view(page, "Calendar")
    assert lit_weeks(page) == []


def test_bar_of_weeks_opens_the_calendar_from_the_titles(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, *titles_of_every_kind())
    choose_view(page, "Titles")
    wait_for_landing(page)
    box = page.get_by_role("slider", name="Weeks").bounding_box()
    page.mouse.click(box["x"] + 3, middle_of(box)[1])
    page.locator(".diary-calendar").wait_for()
    assert month_shown(page) == "January 2026"
    page.go_back()
    page.locator(".diary-titles").wait_for()
    page.get_by_role("slider", name="Weeks").focus()
    page.keyboard.press("End")
    page.keyboard.press("PageDown")
    page.keyboard.press("Enter")
    page.locator(".diary-calendar").wait_for()
    assert month_shown(page) == "March 2026"


def dates(page) -> list[str]:
    """The rows of an open title, below their months."""
    return [" | ".join(row) for row in page.locator(".diary-dates :is(h3, button)").evaluate_all(
        "all => all.map(row => row.matches('h3') ? [row.innerText] : [...row.children].map(part => part.innerText))")]


def open_title(page, name: str) -> None:
    choose_view(page, "Titles")
    wait_for_landing(page)
    card(page, name).click()
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)


def current_dates(page) -> list[str]:
    return page.locator(".diary-dates [aria-current]").evaluate_all("all => all.map(row => row.getAttribute('aria-label'))")


def test_open_title_shows_all_its_dates_by_month(page):
    answer_with(page, *titles_of_every_kind())
    open_title(page, "Lost")
    assert page.inner_text(".diary-title h2") == "Lost"
    text = page.inner_text(".diary-title .diary-text")
    assert "3 episodes · 2 h 40 min" in text
    assert text.split("First")[1].split() == ["5", "March", "2026", "Last", "20", "March", "2026"]
    assert dates(page) == ["March 2026", "Fri 20 | S2 E1 Part 1 | 20:15", "Thu 5 | S1 E3 Part 3 · Stopped at 40% | 20:15", " | S1 E2 Part 2 | 20:15", " | S1 E1 Part 1 | 20:15"]
    assert lit_weeks(page) == [9, 11]


def test_open_movie_shows_every_time_it_was_watched(page):
    titles, entries = titles_of_every_kind()
    answer_with(page, titles, [*entries, movie_entry(1, "2026-05-01") | UNFINISHED])
    open_title(page, "Brazil")
    assert "1990 · Finished twice · 5 h" in page.inner_text(".diary-title .diary-text")
    assert dates(page) == ["May 2026", "Fri 1 | 1 h 40 min · Stopped at 40% | 20:15", "March 2026", "Sat 21 | 1 h 40 min | 20:15", "January 2026", "Thu 1 | 1 h 40 min | 20:15"]


def test_date_of_a_title_leads_to_its_day_in_the_timeline(page):
    answer_with(page, *titles_of_every_kind())
    open_title(page, "Lost")
    page.get_by_role("button", name="Thursday, 5 March 2026: S1 E2 Part 2, 20:15").click()
    page.locator(".diary-stage").wait_for()
    wait_until_middle(page)
    assert stage(page) == ("Thursday, 5 March 2026", "Lost")
    assert page.locator(".diary-strip button").count() == 7  # all of them again


def test_bar_of_weeks_and_arrow_keys_stay_within_an_open_title(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, MOVIES, [movie_entry(0 if n in (10, 100, 180) else 1 + n % 3, (date(2026, 1, 1) + timedelta(days=n)).isoformat()) for n in range(200)])
    open_title(page, "Alien")
    assert current_dates(page) == ["Tuesday, 30 June 2026: 1 h 40 min, 20:15"]
    box = page.get_by_role("slider", name="Weeks").bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.4, middle_of(box)[1])  # day 80
    assert current_dates(page) == ["Saturday, 11 April 2026: 1 h 40 min, 20:15"]
    assert "Apr 2026" in page.inner_text(".diary-pointer")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    assert current_dates(page) == ["Sunday, 11 January 2026: 1 h 40 min, 20:15"]
    assert page.inner_text(".diary-title h2") == "Alien"
    choose_view(page, "Timeline")
    assert stage(page) == ("Sunday, 11 January 2026", "Alien")


def test_dates_of_a_title_can_be_used_with_the_keyboard(page):
    answer_with(page, [SERIES], [series_entry(0, (date(2026, 1, 1) + timedelta(days=n)).isoformat(), [(1, n + 1)]) for n in range(150)])
    choose_view(page, "Titles")
    wait_for_landing(page)
    card(page, "Lost").focus()
    page.keyboard.press("Enter")
    wait_until(page, "document.activeElement.closest('.diary-dates')")
    assert page.locator(".diary-dates button[tabindex='0']").count() == 1
    for _ in range(60):
        page.keyboard.press("ArrowDown")  # they are listed newest first
    row = page.evaluate("document.activeElement.ariaLabel")
    assert row == "Tuesday, 31 March 2026: S1 E90 Part 90, 20:15"
    assert page.locator(".diary-dates [aria-current]").is_visible()
    box, frame = page.locator(".diary-dates [aria-current]").bounding_box(), page.locator(".diary-dates").bounding_box()
    assert frame["y"] <= box["y"] and box["y"] + box["height"] <= frame["y"] + frame["height"]
    page.keyboard.press("Enter")
    page.locator(".diary-stage").wait_for()
    assert stage(page)[0] == "Tuesday, 31 March 2026"


def test_stage_leads_to_all_days_of_a_title(page):
    answer_with(page, *titles_of_every_kind())
    assert page.get_by_role("button", name="Watched on").count() == 0  # only this one day
    for _ in range(3):
        page.keyboard.press("ArrowLeft")
    page.get_by_role("button", name="Watched on 2 days").click()
    page.locator(".diary-title").wait_for()
    assert page.inner_text(".diary-title h2") == "Brazil"
    assert current_dates(page) == ["Saturday, 21 March 2026: 1 h 40 min, 20:15"]


def many_titles(count: int) -> tuple[list[dict], list[dict]]:
    return [MOVIES[0] | {"name": f"Movie {n}"} for n in range(count)], [
        movie_entry(n, (date(2026, 6, 30) - timedelta(days=count - n)).isoformat()) for n in range(count)]


def scrolled_cards(page) -> float:
    page.locator(".diary-titles").wait_for()
    wait_for_landing(page)
    return page.evaluate("document.querySelector('.diary-cards').scrollTop")


def test_way_back_leads_to_the_same_place_in_the_list(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, *many_titles(200))
    choose_view(page, "Titles")
    choose_view(page, "Name")
    wait_for_landing(page)
    page.evaluate("document.querySelector('.diary-cards').scrollTop = 1500")
    x, y = middle_of(page.locator(".diary-cards button").nth(60).bounding_box())
    for way_back in (lambda: page.get_by_role("button", name="All titles").click(), page.go_back):
        page.mouse.click(x, y)
        page.locator(".diary-title").wait_for()
        wait_for_landing(page)
        way_back()
        assert scrolled_cards(page) == 1500


def test_open_title_is_in_the_address(page):
    answer_with(page, *titles_of_every_kind())
    open_title(page, "Lost")
    page.keyboard.press("ArrowLeft")
    wait_until(page, "location.search.includes('2026-03-05')")
    page.reload(wait_until="networkidle")
    assert page.inner_text(".diary-title h2") == "Lost"
    assert current_dates(page)[0] == "Thursday, 5 March 2026: S1 E3 Part 3, 20:15, Stopped at 40%"
    assert page.get_by_role("button", name="Titles", exact=True).get_attribute("aria-pressed") == "true"
    page.get_by_role("button", name="All titles").click()
    page.locator(".diary-titles").wait_for()
    wait_for_landing(page)
    card(page, "alien").click()
    wait_until(page, "document.querySelector('.diary-title h2')?.innerText === 'alien'")
    page.evaluate("history.go(-2)")  # from one title to the other
    wait_until(page, "document.querySelector('.diary-title h2')?.innerText === 'Lost'")
    assert lit_weeks(page) == [9, 11] and current_dates(page)[0].startswith("Thursday, 5 March")
    page.go_forward()
    page.locator(".diary-titles").wait_for()
    # Another title was watched later that day, and the entry of Dark is gone
    page.goto(f"{page.base}/users/u0/diary?view=dates&title=Lost&entry=2026-04-02.1", wait_until="networkidle")
    assert page.inner_text(".diary-title h2") == "Lost"
    assert current_dates(page) == ["Friday, 20 March 2026: S2 E1 Part 1, 20:15"]


def test_search_and_filter_lead_from_an_open_title_to_the_list(page):
    answer_with(page, *titles_of_every_kind())
    open_title(page, "Lost")
    page.locator(".diary input").press_sequentially("bra", delay=20)
    page.locator(".diary-titles").wait_for()
    wait_for_landing(page)
    assert [lines[0] for lines in cards(page)] == ["Brazil"]
    assert page.locator(".diary input").input_value() == "bra"
    page.go_back()  # to a title that the search leaves out
    page.locator(".diary-title").wait_for()
    assert page.inner_text(".diary-title h2") == "Lost" and page.locator(".diary input").input_value() == ""
    choose_view(page, "Movies")
    page.locator(".diary-titles").wait_for()
    assert [lines[0] for lines in cards(page)] == ["alien", "Brazil"]


def test_poster_flies_between_card_and_stage(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    answer_with(page, *many_titles(60))
    choose_view(page, "Titles")
    wait_for_landing(page)
    small = card(page, "Movie 30").locator(".diary-poster").bounding_box()["width"]
    card(page, "Movie 30").click()
    wait_for_flight(page)
    there = flights(page)
    large = page.locator(".diary-title .diary-poster").bounding_box()["width"]
    assert large > 3 * small
    assert list(there.values()) == [[pytest.approx(small, abs=2), pytest.approx(large, abs=2)]]
    wait_for_landing(page)
    page.go_back()
    wait_for_flight(page)
    assert list(flights(page).values()) == [[pytest.approx(large, abs=2), pytest.approx(small, abs=2)]]


def test_title_has_the_same_stage_as_the_timeline(page):
    for size in ((1440, 900), (1280, 640), (1024, 1366), (900, 700), (870, 1100), (390, 844), (320, 568), (844, 390)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        answer_with(page, [SERIES], [series_entry(0, (date(2026, 1, 1) + timedelta(days=n)).isoformat(), [(1, n + 1)]) for n in range(90)])
        places = []
        for part in (".diary-stage", ".diary-title"):
            places.append(page.evaluate("""part => [' .diary-poster', ' h2'].map(which => {
                const box = document.querySelector(part + which).getBoundingClientRect();
                return [box.x, box.y + scrollY, box.height].map(Math.round).join(' ');
            })""", part))
            if part == ".diary-stage":
                page.get_by_role("button", name="Watched on 90 days").click()
                page.locator(".diary-title").wait_for()
                wait_for_landing(page)
        assert places[0] == places[1], size
        poster, text, rows, bar = (page.locator(part).bounding_box() for part in (".diary-title .diary-poster", ".diary-title .diary-text", ".diary-dates", ".diary-weeks"))
        assert rows["y"] + rows["height"] <= bar["y"] and rows["height"] > 90
        if size[0] <= 860:
            assert rows["y"] >= max(poster["y"] + poster["height"], text["y"] + text["height"])
        else:  # beside the text, or below it if there is no room
            assert rows["x"] >= poster["x"] + poster["width"]
            assert rows["x"] >= text["x"] + text["width"] or rows["y"] >= text["y"] + text["height"]
            assert text["width"] > 240
        assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def list_left_at(page, top: int) -> None:
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, *many_titles(300))
    choose_view(page, "Titles")
    wait_for_landing(page)
    page.evaluate("top => { document.querySelector('.diary-cards').scrollTop = top; }", top)


@pytest.mark.parametrize("change", [lambda page: page.fill(".diary input", "movie"), lambda page: choose_view(page, "Movies")])
def test_list_begins_at_the_top_after_a_search_or_filter_in_an_open_title(page, change):
    list_left_at(page, 3000)
    page.locator(".diary-cards button").nth(120).click()
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)
    change(page)
    assert scrolled_cards(page) == 0 and len(cards(page)) == 300


def test_back_to_the_list_after_a_search_shows_the_title(page):
    list_left_at(page, 3000)
    page.locator(".diary-cards button", has_text="Movie 179").click()
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)
    page.fill(".diary input", "Movie 5")
    scrolled_cards(page)
    page.go_back()
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)
    page.go_back()
    assert scrolled_cards(page) > 0
    assert page.evaluate("""() => {
        const card = document.querySelector('.diary-cards [title="Movie 179"]').getBoundingClientRect(), list = document.querySelector('.diary-cards').getBoundingClientRect();
        return card.top >= list.top && card.bottom <= list.bottom;
    }""")


def test_back_from_the_calendar_leads_to_the_same_place_in_the_list(page):
    list_left_at(page, 1500)
    page.mouse.click(*middle_of(page.get_by_role("slider", name="Weeks").bounding_box()))
    page.locator(".diary-calendar").wait_for()
    wait_for_landing(page)
    page.go_back()
    assert scrolled_cards(page) == 1500


def test_order_of_the_titles_stays_after_a_reload(page):
    answer_with(page, *titles_of_every_kind())
    choose_view(page, "Titles")
    choose_view(page, "Name")
    page.reload(wait_until="networkidle")
    assert [lines[0] for lines in cards(page)] == ["alien", "Brazil", "Dark", "Lost", "Pilot"]
    assert page.get_by_role("button", name="Name", exact=True).get_attribute("aria-pressed") == "true"


def test_cards_are_a_single_stop_of_the_tab_key(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, *many_titles(60))
    choose_view(page, "Titles")
    wait_for_landing(page)
    page.get_by_role("button", name="Name", exact=True).focus()

    def focused():
        return page.evaluate("document.activeElement.title")

    page.keyboard.press("Tab")
    assert focused() == "Movie 59"
    page.keyboard.press("ArrowRight")
    assert focused() == "Movie 58"
    page.keyboard.press("ArrowDown")  # the window has room for four in a row
    assert focused() == "Movie 54"
    page.keyboard.press("ArrowUp")
    assert focused() == "Movie 58"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.ariaLabel") == "Weeks"
    page.keyboard.press("Shift+Tab")
    assert focused() == "Movie 58"


def test_chosen_filter_does_not_close_an_open_title(page):
    answer_with(page, *titles_of_every_kind())
    open_title(page, "Lost")
    choose_view(page, "All")
    page.wait_for_timeout(300)
    assert page.locator(".diary-title").is_visible()


def test_open_title_with_a_long_name_hides_nothing(page):
    names = ("Harry Potter and the Prisoner of Azkaban", "The Lord of the Rings: The Fellowship of the Ring")
    titles = [{"id": "7", "name": name, "year": 2001, "type": "Movie"} for name in names]
    for size in ((1440, 900), (1280, 720), (1024, 768), (900, 1000), (862, 1100), (390, 844)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        answer_with(page, titles, [movie_entry(n % 2, f"2026-03-{n + 1:02}") for n in range(12)])
        for name in names:
            open_title(page, name)
            text = page.locator(".diary-title .diary-text").evaluate("text => [text.scrollHeight - text.clientHeight, text.scrollWidth - text.clientWidth]")
            assert max(text) <= 1, (size, name, text)
            assert page.locator(".diary-dates").bounding_box()["height"] > 90


def test_card_shows_the_date_beside_a_long_name_of_an_episode(page):
    evening = series_entry(0, "2026-03-05", [(1, None)])
    evening["episodes"][0]["name"] = "The one with a name that is far too long for any card " * 2
    answer_with(page, [SERIES], [evening])
    choose_view(page, "Titles")
    card_box, day = card(page, "Lost").bounding_box(), page.get_by_text("5 Mar 2026").bounding_box()
    assert day["width"] > 40 and day["x"] + day["width"] <= card_box["x"] + card_box["width"]


def test_resting_mouse_leaves_the_light_to_the_keyboard(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    titles, _ = many_titles(100)
    answer_with(page, titles, [movie_entry(n, (date(2024, 1, 1) + timedelta(weeks=n)).isoformat()) for n in range(100)])
    choose_view(page, "Titles")
    wait_for_landing(page)
    page.locator(".diary-cards button").nth(5).hover()
    page.locator(".diary-cards button").first.focus()
    for _ in range(12):  # the list scrolls below the mouse
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(40)
    page.wait_for_timeout(200)
    assert scrolled_cards(page) > 0
    assert page.evaluate("document.activeElement.title") == "Movie 51"
    assert lit_weeks(page) == [51]
    page.locator(".diary-cards button", has_text="Movie 58").hover()
    assert lit_weeks(page) == [58]
    page.locator(".diary h1").hover()
    assert lit_weeks(page) == [51]


def test_rest_of_a_finished_title_is_not_marked_as_stopped(page):
    """Such as the credits on the next evening."""
    rest = {"finished": False, "stopped_at": None}
    episode = series_entry(1, "2026-03-04", [(1, 1)]) | rest
    episode["episodes"][0] |= rest
    answer_with(page, [MOVIES[0], SERIES], [movie_entry(0, "2026-03-01"), movie_entry(0, "2026-03-02") | rest, movie_entry(0, "2026-03-03") | UNFINISHED, episode])

    def looks(where):
        return page.locator(where).evaluate_all("all => all.map(poster => getComputedStyle(poster).filter !== 'none')")

    assert looks(".diary-strip .diary-poster") == [False, False, True, False]
    choose_view(page, "Calendar")
    assert looks(".diary-calendar .diary-poster") == [False, False, True, False]
    open_title(page, "Alien")
    colours = page.locator(".diary-dates button > :nth-child(2)").evaluate_all("all => all.map(text => getComputedStyle(text).color)")
    assert colours[1] == colours[2] != colours[0]


def test_flight_leaves_no_name_behind(page):
    answer_with(page, MOVIES, many_entries(40))
    for view in ("Calendar", "Titles"):
        choose_view(page, view)
        wait_for_landing(page)
        page.get_by_role("button", name="Timeline", exact=True).click()
        wait_for_flight(page)
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("ArrowLeft")
        wait_for_landing(page)
        page.wait_for_timeout(100)
        assert page.locator("[style*=view-transition-name]").count() == 0


RED = {"content_type": "image/svg+xml", "headers": {"Cache-Control": "max-age=60"},
       "body": '<svg xmlns="http://www.w3.org/2000/svg" width="150" height="225"><rect width="150" height="225" fill="red"/></svg>'}
WITH_POSTERS = [title | {"id": f"10{n}"} for n, title in enumerate(MOVIES)]


def answer_with_posters(page, entries: list[dict], address: str = "", titles: list[dict] = WITH_POSTERS) -> list[str]:
    """A diary whose posters are red. The list gets the addresses of those the page asks for."""
    asked = []

    def answer_image(route):
        asked.append(route.request.url)
        route.fulfill(**RED)

    page.route("**/api/img/**", answer_image)
    answer_with(page, titles, entries, address=address)
    return asked


# One poster for each month, and one for the rest of March, which reaches far beyond the strip
MONTHS = [movie_entry(0, "2026-02-27"), movie_entry(1, "2026-03-01"), *(movie_entry(2, f"2026-03-{day:02}") for day in range(2, 31)), movie_entry(3, "2026-04-02")]


def has_poster(asked: list[str], number: int) -> bool:
    return any(f"/10{number}?" in url for url in asked)


def test_posters_of_the_month_are_loaded_before_the_calendar_opens(page):
    page.set_viewport_size({"width": 390, "height": 844})
    asked = answer_with_posters(page, MONTHS, "?entry=2026-03-30")
    page.wait_for_timeout(300)
    assert has_poster(asked, 1)
    assert not has_poster(asked, 0)  # that of another month


def test_posters_of_the_month_are_loaded_from_the_titles_too(page):
    page.set_viewport_size({"width": 390, "height": 844})
    titles = [{"id": f"10{n}", "name": f"Movie {n}", "year": 1990, "type": "Movie"} for n in range(120)]
    asked = answer_with_posters(page, [movie_entry(n, f"2026-03-{n // 4 + 1:02}") for n in range(120)], "?view=titles", titles)
    page.wait_for_timeout(300)
    assert page.locator(".diary-cards button").count() == 120
    assert has_poster(asked, 0)  # its card is the last one, far below


def test_calendar_loads_the_posters_of_the_months_beside_it(page):
    page.set_viewport_size({"width": 390, "height": 844})
    asked = answer_with_posters(page, MONTHS, "?entry=2026-03-15")
    page.wait_for_timeout(300)
    assert not has_poster(asked, 0) and not has_poster(asked, 3)
    choose_view(page, "Calendar")
    wait_for_landing(page)
    page.wait_for_timeout(300)
    assert month_shown(page) == "March 2026"
    assert has_poster(asked, 0) and has_poster(asked, 3)


def test_pointer_on_the_calendar_button_loads_the_posters_at_once(page):
    page.set_viewport_size({"width": 390, "height": 844})
    asked = answer_with_posters(page, MONTHS, "?entry=2026-04-02")
    page.wait_for_timeout(300)
    assert not has_poster(asked, 1)
    # Before the page rests, which it does after 120 ms
    loaded = page.evaluate("""() => {
        const before = performance.now(), sources = [], source = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
        Object.defineProperty(HTMLImageElement.prototype, 'src', { ...source, set(url) { sources.push(url); source.set.call(this, url); } });
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
        document.querySelector('[data-view=calendar]').dispatchEvent(new PointerEvent('pointerenter'));
        return sources;
    }""")
    assert has_poster(loaded, 1)


def open_calendar_with_late_poster(page) -> list:
    """Of the first day. Gives the requests for it, which wait for their answer."""
    late = []
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**/api/img/**", lambda route: late.append(route) if "/101?" in route.request.url else route.fulfill(**RED))
    page.route("**/api/users/u0/diary/seen", lambda route: route.fulfill(json={"titles": []}))
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": WITH_POSTERS, "entries": MONTHS}))
    page.goto(f"{page.base}/users/u0/diary?entry=2026-03-15")
    page.locator(".diary-stage h2").wait_for()
    page.wait_for_timeout(300)
    page.get_by_role("button", name="Calendar", exact=True).click()
    wait_for_flight(page)
    return late


def test_late_poster_fades_in(page):
    late = open_calendar_with_late_poster(page)
    opacity = "+getComputedStyle(document.querySelector('.diary-days .diary-poster')).opacity"
    assert page.evaluate(opacity) == 0
    for route in late:
        route.fulfill(**RED)
    wait_until(page, f"{opacity} === 1")


def test_poster_that_is_late_and_missing_does_not_end_the_flight(page):
    late = open_calendar_with_late_poster(page)
    page.evaluate("document.getAnimations().forEach(animation => animation.pause())")  # so that it lasts
    for route in late:
        route.fulfill(status=404)
    page.locator(".diary-days .diary-no-poster").wait_for(state="attached")
    page.wait_for_timeout(100)
    assert page.evaluate("document.documentElement.matches(':active-view-transition')")
    page.evaluate("document.getAnimations().forEach(animation => animation.finish())")


def test_days_and_page_have_the_colours_of_their_poster(page):
    answer_with_posters(page, many_entries(4))
    choose_view(page, "Calendar")
    for colours, red in ((".diary-tint", 140), (".diary-backdrop", 255)):
        wait_until(page, f"""(() => {{
            const made = document.querySelector('{colours}');
            if (!made) return false;
            const [red, green, blue, alpha] = made.getContext('2d').getImageData(made.width / 2, made.height / 2, 1, 1).data;
            return Math.abs(red - {red}) < 3 && !green && !blue && alpha === 255;
        }})()""")


def posters_in_five_flights(page, slow: str) -> list[int]:
    """How many posters fly each time the view changes. A frame takes 32 ms while *slow*, a condition in JavaScript."""
    page.add_init_script(f"""
        const ask = window.requestAnimationFrame;
        window.requestAnimationFrame = call => {slow} ? setTimeout(call, 32) : ask(call);
        window.flying = [];
        const start = Document.prototype.startViewTransition;
        Document.prototype.startViewTransition = function(change) {{
            const flight = start.call(this, change);
            flight.ready.then(() => flying.push(document.getAnimations().filter(a => a.effect.pseudoElement?.startsWith('::view-transition-group(diary-')).length));
            return flight;
        }};
    """)
    answer_with(page, MOVIES, many_entries(40))
    for view in ("Calendar", "Timeline", "Calendar", "Timeline", "Calendar"):
        choose_view(page, view)
        wait_for_landing(page)
        page.wait_for_timeout(500)
    return page.evaluate("flying")


def test_slow_flights_become_simpler(page):
    flying = posters_in_five_flights(page, "document.documentElement.matches(':active-view-transition')")
    assert min(flying[:2]) > 1
    assert flying[2:] == [1, 1]  # that of the entry, and then none
    page.reload(wait_until="networkidle")
    choose_view(page, "Timeline")
    assert page.evaluate("flying") == []


def test_all_posters_fly_on_a_screen_that_always_has_few_frames(page):
    """Such as in Safari while it saves power."""
    flying = posters_in_five_flights(page, "true")
    assert len(flying) == 5
    assert min(flying) > 1


def test_interrupted_flights_are_not_slow(page):
    page.add_init_script("""
        window.flights = 0;
        const start = Document.prototype.startViewTransition;
        Document.prototype.startViewTransition = function(change) {
            const flight = start.call(this, change);
            window.flights++;
            flight.ready.then(() => setTimeout(() => flight.skipTransition(), 8), () => {});  // before its first frame, or soon after
            return flight;
        };
    """)
    answer_with(page, MOVIES, many_entries(40))
    for view in ("Calendar", "Timeline", "Calendar", "Timeline", "Calendar"):
        choose_view(page, view)
        wait_for_landing(page)
        page.wait_for_timeout(300)
    assert page.evaluate("flights") == 5


def test_interrupted_flight_stops_counting_its_frames(page):
    page.add_init_script("""
        window.frames_asked = 0;
        const ask = window.requestAnimationFrame;
        window.requestAnimationFrame = call => { window.frames_asked++; return ask(call); };
    """)
    answer_with(page, MOVIES, many_entries(40))
    page.get_by_role("button", name="Calendar", exact=True).click()
    wait_for_flight(page)
    page.evaluate("document.querySelector('[data-view=timeline]').click()")  # nothing can be clicked with the mouse now
    wait_until(page, """() => new Promise(done => {
        const before = frames_asked;
        setTimeout(() => done(frames_asked - before < 5), 300);
    })""")


def test_poster_of_a_covered_card_does_not_fly(page):
    list_left_at(page, 1500)
    page.evaluate("""() => {
        const list = document.querySelector('.diary-cards'), card = [...list.querySelectorAll('button')].find(card => card.offsetTop + card.offsetHeight > list.scrollTop + 60);
        list.scrollTop = card.offsetTop + card.offsetHeight - 10;
        card.click();
    }""")
    wait_until(page, "document.getAnimations().some(a => a.effect.pseudoElement)")
    page.wait_for_timeout(100)
    widths = list(flights(page).values())
    assert not widths or widths[0][0] == pytest.approx(widths[0][1], abs=2)  # it only appears, at its size
    wait_for_landing(page)


SEEN = [{"id": "m1", "name": "Alien", "year": 1979, "type": "Movie"}, {"id": "s1", "name": "Severance", "year": None, "type": "Series"}]


def test_titles_seen_according_to_emby_are_cards_without_a_date(page):
    titles, entries = titles_of_every_kind()
    answer_with(page, titles, entries, SEEN)
    choose_view(page, "Titles")
    assert cards(page)[-2:] == [["Alien", "Seen according to Emby"], ["Severance", "Seen according to Emby"]]
    assert page.inner_text(".diary-titles h2") == "7 titles"
    assert page.inner_text(".diary-titles .diary-sums") == "2 movies · 4 episodes · 9 h"

    def names():
        return [lines[0] for lines in cards(page)]

    choose_view(page, "Most time")
    assert names()[-2:] == ["Alien", "Severance"]
    choose_view(page, "Name")
    assert names() == ["alien", "Alien", "Brazil", "Dark", "Lost", "Pilot", "Severance"]
    choose_view(page, "Series")
    assert names() == ["Dark", "Lost", "Pilot", "Severance"]
    page.fill(".diary input", "seve")  # matches nothing in the diary
    assert names() == ["Severance"] and page.inner_text(".diary-titles .diary-sums") == ""
    page.locator(".diary h1").click()
    page.keyboard.press("ArrowRight")
    assert "Severance" in page.evaluate("document.activeElement.innerText")
    assert lit_weeks(page) == [] and page.locator(".diary-weeks.is-lit").count() == 0
    for view in ("Timeline", "Calendar"):
        choose_view(page, view)
        wait_for_landing(page)
        assert "Nothing found." in page.inner_text(".diary")
        assert page.get_by_text("Severance").count() == 0


def test_opened_title_seen_according_to_emby_has_no_time(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    answer_with(page, *many_titles(200), SEEN)
    choose_view(page, "Titles")
    wait_for_landing(page)
    page.evaluate("document.querySelector('.diary-cards').scrollTop = 1e6")
    left_at = scrolled_cards(page)
    card(page, "Alien").click()
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)
    assert page.inner_text(".diary-title h2") == "Alien"
    text = page.inner_text(".diary-title .diary-text")
    assert "1979 · Seen according to Emby" in text and "Time unknown" in text and "First" not in text
    assert dates(page) == [] and page.get_attribute(".diary-title a", "href") == "/item/m1"
    page.keyboard.press("ArrowLeft")
    assert page.inner_text(".diary-title h2") == "Alien"
    page.get_by_role("button", name="All titles").click()
    assert scrolled_cards(page) == left_at
    page.go_back()
    wait_until(page, "document.querySelector('.diary-title h2')?.innerText === 'Alien'")
    wait_for_landing(page)
    # The place in time is the same as before
    choose_view(page, "Timeline")
    wait_for_landing(page)
    assert stage(page) == ("Monday, 29 June 2026", "Movie 199")
    assert "seen" not in page.url


def test_title_seen_according_to_emby_is_in_the_address(page):
    answer_with(page, [MOVIES[0]], [movie_entry(0, "2026-03-01")], SEEN)  # another movie of the same name
    open_title(page, "Severance")
    page.go_back()
    page.locator(".diary-titles").wait_for()
    wait_for_landing(page)
    page.locator(".diary-cards button").nth(1).click()
    wait_until(page, "document.querySelector('.diary-title h2')?.innerText === 'Alien'")
    page.reload(wait_until="networkidle")
    page.get_by_text("Time unknown").wait_for()
    assert "1979" in page.inner_text(".diary-title .diary-text")
    # Emby does not have it any more
    page.goto(f"{page.base}/users/u0/diary?view=dates&seen=gone", wait_until="networkidle")
    assert len(cards(page)) == 3
    wait_until(page, "!location.search.includes('seen')")


def test_poster_of_a_title_seen_according_to_emby_flies_only_from_its_card(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    answer_with(page, *many_titles(6), SEEN)
    choose_view(page, "Titles")
    wait_for_landing(page)
    small = card(page, "Alien").locator(".diary-poster").bounding_box()["width"]
    card(page, "Alien").click()
    wait_for_flight(page)
    there = flights(page)
    large = page.locator(".diary-title .diary-poster").bounding_box()["width"]
    assert list(there.values()) == [[pytest.approx(small, abs=2), pytest.approx(large, abs=2)]]


def answer_late(page, titles, entries, address="") -> list:
    """Opens the diary. What is seen according to Emby is asked for, but only answered by the test."""
    waiting = []
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": titles, "entries": entries}))
    page.route("**/api/users/u0/diary/seen", lambda route: waiting.append(route))
    page.goto(f"{page.base}/users/u0/diary{address}")
    page.locator(".diary.is-open").wait_for()
    return waiting


def wait_for_cards(page, count: int) -> None:
    wait_until(page, "count => document.querySelectorAll('.diary-cards button').length === count", count)


def test_diary_works_while_emby_is_slow_or_gone(page):
    waiting = answer_late(page, *titles_of_every_kind())
    choose_view(page, "Titles")
    wait_for_landing(page)
    card(page, "Brazil").focus()
    assert len(cards(page)) == 5
    waiting.pop().fulfill(json={"titles": SEEN})
    wait_for_cards(page, 7)
    assert "Brazil" in page.evaluate("document.activeElement.innerText")  # nothing else has changed
    assert lit_weeks(page) == [0, 11]
    page.reload()
    page.locator(".diary-titles").wait_for()
    wait_for_cards(page, 5)
    waiting.pop().abort()
    page.wait_for_timeout(100)
    assert len(cards(page)) == 5 and page.locator(".diary .empty-state").count() == 0


def test_titles_of_a_late_server_are_added_without_a_reload(page):
    first, second = SEEN[:1], [{**SEEN[0], "id": "other-server"}, *SEEN[1:]]  # the same title, under its ID on the server that was late
    waiting = answer_late(page, *titles_of_every_kind(), f"?view=dates&seen={SEEN[1]['id']}")
    wait_until(page, "document.querySelectorAll('.diary-cards button').length === 5")
    waiting.pop().fulfill(json={"titles": first, "is_late": True})
    wait_for_cards(page, 6)
    while not waiting:
        page.wait_for_timeout(20)
    waiting.pop().fulfill(json={"titles": second, "is_late": False})
    page.locator(".diary-title").wait_for()
    assert page.inner_text(".diary-title h2") == SEEN[1]["name"]
    page.wait_for_timeout(200)
    assert not waiting
    choose_view(page, "Titles")
    wait_for_cards(page, 7)


def test_late_titles_open_a_diary_without_entries(page):
    waiting = []
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": [], "entries": []}))
    page.route("**/api/users/u0/diary/seen", lambda route: waiting.append(route))
    page.goto(f"{page.base}/users/u0/diary")
    page.locator(".diary .empty-state").wait_for()
    waiting.pop().fulfill(json={"titles": [], "is_late": True})
    while not waiting:
        page.wait_for_timeout(20)
    assert page.locator(".diary .empty-state").is_visible()
    waiting.pop().fulfill(json={"titles": SEEN, "is_late": False})
    wait_for_cards(page, 2)


def test_a_server_that_stays_late_is_not_asked_for_ever(page):
    asked = []

    def answer(route):
        asked.append(route)
        route.fulfill(json={"titles": SEEN[:1], "is_late": True})
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": [], "entries": []}))
    page.route("**/api/users/u0/diary/seen", answer)
    page.goto(f"{page.base}/users/u0/diary?view=dates&seen=gone", wait_until="networkidle")
    assert len(asked) == 6
    wait_for_cards(page, 1)
    wait_until(page, "!location.search.includes('seen')")


def test_late_answer_opens_the_title_of_the_address(page):
    waiting = answer_late(page, *titles_of_every_kind(), "?entry=2026-03-05.1")
    waiting.pop().fulfill(json={"titles": SEEN})
    choose_view(page, "Titles")
    wait_for_cards(page, 7)
    open_title(page, "Severance")
    choose_view(page, "Timeline")
    wait_for_landing(page)
    page.keyboard.press("ArrowRight")
    wait_until(page, "location.search.includes('2026-03-20')")
    page.reload()
    page.locator(".diary.is-open").wait_for()
    choose_view(page, "Movies")
    page.go_back()  # to another entry, and to a title that the filter leaves out
    page.locator(".diary-titles").wait_for()
    page.wait_for_timeout(500)  # until the address would have been written
    waiting.pop().fulfill(json={"titles": SEEN})
    page.locator(".diary-title").wait_for()
    wait_for_landing(page)
    assert page.inner_text(".diary-title h2") == "Severance" and "seen=s1" in page.url
    assert page.locator('.diary [data-type=""]').get_attribute("aria-pressed") == "true"


def test_late_answer_does_not_interrupt(page):
    waiting = answer_late(page, *titles_of_every_kind(), "?view=dates&seen=s1")
    choose_view(page, "Name")
    waiting.pop().fulfill(json={"titles": SEEN})
    wait_for_cards(page, 7)
    assert page.locator(".diary-title").is_hidden()
    wait_until(page, "!location.search.includes('seen')")


def test_late_answer_keeps_the_place_in_the_list(page):
    page.set_viewport_size({"width": 1200, "height": 800})
    seen = [SEEN[0] | {"id": f"a{n}", "name": f"A {n}"} for n in range(60)]  # all before the others
    waiting = answer_late(page, *many_titles(200))
    choose_view(page, "Titles")
    choose_view(page, "Name")
    wait_for_landing(page)
    page.evaluate("document.querySelector('.diary-cards').scrollTop = 1500")
    before = card(page, "Movie 60").bounding_box()
    waiting.pop().fulfill(json={"titles": seen})
    wait_for_cards(page, 260)
    assert card(page, "Movie 60").bounding_box() == before
    # The same while a title is open
    page.reload()
    page.locator(".diary-titles").wait_for()
    page.evaluate("document.querySelector('.diary-cards').scrollTop = 1500")
    card(page, "Movie 60").click()
    page.locator(".diary-title").wait_for()
    with page.expect_response("**/diary/seen"):
        waiting.pop().fulfill(json={"titles": seen})
    wait_for_landing(page)
    page.go_back()
    wait_for_cards(page, 260)
    assert scrolled_cards(page) > 1500
    box, frame = card(page, "Movie 60").bounding_box(), page.locator(".diary-cards").bounding_box()
    assert frame["y"] <= box["y"] <= frame["y"] + frame["height"] - box["height"]


def test_without_entries_the_diary_opens_with_the_titles_seen_according_to_emby(page):
    answer_with(page, [], [], SEEN)
    page.locator(".diary-titles").wait_for()
    assert page.get_by_role("button", name="Titles", exact=True).get_attribute("aria-pressed") == "true"
    assert cards(page) == [["Alien", "Seen according to Emby"], ["Severance", "Seen according to Emby"]]
    page.locator(".diary h1").click()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    assert "Severance" in page.evaluate("document.activeElement.innerText")
    choose_view(page, "Movies")
    assert [name for name, _ in cards(page)] == ["Alien"]
    choose_view(page, "Name")
    page.fill(".diary input", "seve")
    assert cards(page) == [] and page.inner_text(".diary-titles .empty-state") == "Nothing found."
    for view in ("Timeline", "Calendar"):
        choose_view(page, view)
        wait_for_landing(page)
        assert page.locator(".diary .empty-state:visible").all_inner_texts() == ["Nothing watched yet."]
    choose_view(page, "All")
    page.fill(".diary input", "")
    choose_view(page, "Titles")
    wait_for_landing(page)
    card(page, "Alien").click()
    page.get_by_text("Time unknown").wait_for()
    wait_for_landing(page)
    page.get_by_role("button", name="All titles").click()
    wait_for_cards(page, 2)


def view_and_title_shown(page) -> tuple[str, str]:
    """The pressed view, and the name of the title that is open."""
    wait_for_landing(page)
    title = page.locator(".diary-title h2")
    return page.locator(".diary [data-view][aria-pressed=true]").inner_text(), title.inner_text() if title.count() else ""


def test_without_entries_view_and_title_stay_after_reload_and_back(page):
    answer_with(page, [], [], SEEN)
    choose_view(page, "Timeline")
    choose_view(page, "Titles")
    open_title(page, "Severance")
    choose_view(page, "Calendar")
    places = [("Titles", ""), ("Timeline", ""), ("Titles", ""), ("Titles", "Severance"), ("Calendar", "")]
    assert view_and_title_shown(page) == places[-1] and "entry" not in page.url
    for place in reversed(places[:-1]):
        page.go_back()
        page.wait_for_timeout(100)
        assert view_and_title_shown(page) == place
        page.reload(wait_until="networkidle")
        page.locator(".diary.is-open").wait_for()
        assert view_and_title_shown(page) == place
    for place in places[1:]:
        page.go_forward()
        page.wait_for_timeout(100)
        assert view_and_title_shown(page) == place


@pytest.mark.parametrize("address", ["?view=dates&seen=gone", "?view=dates&title=Lost&entry=2026-03-01.1"])
def test_without_entries_the_address_of_a_missing_title_leads_to_the_list(page, address):
    answer_with(page, [], [], SEEN, address)
    wait_for_cards(page, 2)
    assert view_and_title_shown(page) == ("Titles", "")


def test_without_entries_a_late_or_failed_answer_shows_no_error(page):
    waiting = []
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": [], "entries": []}))
    page.route("**/api/users/u0/diary/seen", lambda route: waiting.append(route))

    def is_empty():
        return page.locator(".diary .empty-state:visible").all_inner_texts() == ["Nothing watched yet."] and page.locator(".diary-controls").is_hidden()

    for fail in (lambda route: route.abort(), lambda route: route.fulfill(status=500), lambda route: route.fulfill(json={"titles": []})):
        page.goto(f"{page.base}/users/u0/diary")
        page.locator(".diary .empty-state").wait_for()
        fail(waiting.pop())
        page.wait_for_timeout(100)
        assert is_empty()
    page.goto(f"{page.base}/users/u0/diary?view=dates&seen=s1")
    page.locator(".diary .empty-state").wait_for()
    assert is_empty()
    heading = page.locator(".diary h1").bounding_box()
    waiting.pop().fulfill(json={"titles": SEEN})
    page.get_by_text("Time unknown").wait_for()
    assert view_and_title_shown(page) == ("Titles", "Severance")
    assert page.locator(".diary .empty-state").count() == 0 and page.locator(".diary h1").bounding_box() == heading


def test_without_entries_the_frame_is_the_same_as_with_them(page):
    for width, height in ((1440, 900), (900, 700), (390, 844), (320, 568)):
        page.set_viewport_size({"width": width, "height": height})
        places = []
        for entries in ([movie_entry(0, "2026-03-01")], []):
            page.unroute_all()
            page.route("https://fonts.googleapis.com/**", lambda route: route.abort())  # one that fails to load only once moves the search
            answer_with(page, MOVIES[:1] if entries else [], entries, SEEN)
            for view in ("Timeline", "Calendar", "Titles", "title"):
                if view == "title":
                    open_title(page, "Severance")
                else:
                    choose_view(page, view)
                wait_for_landing(page)
                places.append(page.evaluate("""() => ['.diary h1', '.diary-controls', '.diary-controls input', '.diary-weeks'].map(part =>
                    JSON.stringify(document.querySelector(part).getBoundingClientRect()))"""))
                assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
        assert len({tuple(place) for place in places}) == 1
        assert page.get_by_role("slider").count() == 0  # no weeks to choose from


def test_diary_opens_as_usual_with_the_first_play(page):
    answer_with(page, [], [], SEEN)
    page.unroute_all()
    page.route("**/api/users/u0/diary/seen", lambda route: route.fulfill(json={"titles": SEEN}))
    page.route("**/api/users/u0/diary", lambda route: route.fulfill(json={"titles": MOVIES[:1], "entries": [movie_entry(0, "2026-03-01")]}))
    page.reload(wait_until="networkidle")
    assert stage(page) == ("Sunday, 1 March 2026", "Alien")
    assert page.get_by_role("slider").count() == 1


def test_without_entries_the_colours_of_a_title_leave_with_it(page):
    picture = '<svg xmlns="http://www.w3.org/2000/svg" width="2" height="3"/>'
    page.route("**/api/img/**", lambda route: route.fulfill(content_type="image/svg+xml", body=picture))
    answer_with(page, [], [], SEEN)
    open_title(page, "Alien")
    page.locator(".diary-backdrop").wait_for()
    page.go_back()
    wait_until(page, "!document.querySelector('.diary-backdrop')")


def test_diary_of_the_chosen_person_stays_theirs_after_reload_and_back(page):
    page.goto(f"{page.base}/diary", wait_until="networkidle")
    page.click("text=Jonas")
    page.wait_for_selector(".diary h2")
    entry = stage(page)

    def shown():
        page.wait_for_selector(".diary.is-open")
        return page.inner_text(".diary h1"), urlsplit(page.url).path

    jonas = ("Diary of Jonas", "/users/u1/diary")
    for name in ("Calendar", "Titles"):
        choose_view(page, name)
        page.reload(wait_until="networkidle")
        assert shown() == jonas
    page.locator(".diary-cards button").first.click()
    wait_until(page, "document.querySelector('.diary-dates') !== null")
    page.reload(wait_until="networkidle")
    assert shown() == jonas
    for _ in range(3):
        page.go_back(wait_until="networkidle")
        assert shown() == jonas
    assert stage(page) == entry
    page.go_back(wait_until="networkidle")
    assert (urlsplit(page.url).path, page.inner_text("h1")) == ("/diary", "Diary")


@pytest.mark.parametrize("width", [390, 1440])
def test_long_name_of_a_person_moves_nothing(page, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{page.base}/users/u0/diary", wait_until="networkidle")
    controls = page.locator(".diary-controls").bounding_box()
    page.evaluate("document.querySelector('.diary h1 span').textContent = 'of ' + 'Maximiliane Musterfrau '.repeat(5)")
    assert page.locator(".diary-controls").bounding_box() == controls
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
