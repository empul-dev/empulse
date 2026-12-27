"""What only a browser shows: which requests the pages send. Skipped without Playwright, CI runs it as its own job.

    uv run --locked --extra dev --with playwright==1.60.0 pytest tests/test_browser.py
"""

import sys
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


@pytest.mark.parametrize("path", ["/", "/history", "/graphs", "/users", "/libraries", "/cleanup", "/settings"])
def test_page_opens_without_script_errors(page, path):
    assert page.goto(page.base + path, wait_until="networkidle").ok
