"""Texts in other languages: complete translations, and no language that gets into the answer for someone else."""

import re
import sys
from pathlib import Path

import pytest

from empulse import i18n
from empulse.db.cached import cached
from empulse.formatting import format_date, format_date_short, format_hours, format_last_seen, format_month, format_size
from empulse.models import SessionInfo
from empulse.web.api import cached_response
from empulse.web.language import LANGUAGE_COOKIE, preferred_language
from tests.test_web import client  # noqa: F401

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from translations import used_texts  # noqa: E402

TRANSLATED = [name for name in i18n.LANGUAGES if name != i18n.DEFAULT_LANGUAGE]
ORIGIN = {"Origin": "http://test"}


@pytest.fixture
def german():
    i18n.set_language("de")
    yield
    i18n.set_language("en")


def _by_text(catalog):
    return {(message.context, message.id): message for message in catalog if message.id}


@pytest.mark.parametrize("name", TRANSLATED)
def test_every_text_is_translated(name):
    used, translated = _by_text(used_texts()), _by_text(i18n.read_catalog(name))
    assert used.keys() == translated.keys(), "run make translations"
    for key, message in translated.items():
        assert not message.fuzzy, key
        assert sorted(message.locations) == sorted(set(used[key].locations)), f"run make translations: {key}"
        texts = message.string if message.pluralizable else [message.string]
        sources = message.id if message.pluralizable else [message.id]
        for text in texts:
            assert text, f"no translation: {key}"
            assert set(re.findall(r"%\(\w+\)s", text)) == set(re.findall(r"%\(\w+\)s", sources[-1])), key
            assert not re.search(r'[<>"]', text), f"would break the HTML around it: {key}"


def test_templates_only_trust_their_own_texts():
    found = [
        f"{path.name}:{number}"
        for path in (ROOT / "empulse/templates").rglob("*.html")
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"\b(_|[dn]?p?n?gettext)\((?!\s*[\"'])", line)
    ]
    assert not found, f"_() does not escape a value, use | translate: {found}"


# Pages that are still in English. Take one off the list when it is translated, and add none
NOT_TRANSLATED_YET = {
    "cleanup.html", "diaries.html", "diary.html", "graphs.html", "history.html", "item.html", "libraries.html", "library.html",
    "review.html", "reviews.html", "settings.html", "transcoding.html", "unwatched.html", "user.html", "users.html",
    "partials/cleanup_loading.html", "partials/cleanup_table.html", "partials/history_detail.html", "partials/history_table.html",
    "partials/linked_users.html", "partials/play_time_check.html", "partials/play_time_macros.html", "partials/play_time_plays.html",
    "partials/play_time_repairs.html", "partials/play_time_result.html", "partials/playback_import_check.html",
    "partials/playback_import_list.html", "partials/playback_import_result.html", "partials/review_controls.html",
    "partials/review_options.html", "partials/review_titles.html", "partials/servers.html", "partials/stream_charts.html",
    "partials/transcode_causes.html", "partials/unwatched_table.html", "partials/update_status.html", "partials/user_cells.html",
}


def _fixed_texts(template: str) -> list[str]:
    """What a reader sees of a template, or hears, that is not in _(). Texts in its scripts are not found."""
    rest = re.sub(r"\{#.*?#\}|<(script|style|svg)\b.*?</\1>", "", template, flags=re.S)
    rest = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "\0", rest, flags=re.S)
    found = re.findall(r'\b(?:title|aria-label|placeholder|alt)="([^"]*)"', rest) + re.split(r"<[^>]*>|\0", rest)
    words = (" ".join(re.sub(r"&\w+;|\bEmpulse\b", "", text).split()) for text in found)
    return [text for text in words if re.search(r"[^\W\d_]{2}", text) and not text.startswith("/")]  # an address


def test_translated_pages_have_no_fixed_texts():
    templates = ROOT / "empulse/templates"
    found = {str(path.relative_to(templates)): _fixed_texts(path.read_text()) for path in templates.rglob("*.html")}
    forgotten = {name: texts for name, texts in found.items() if texts and name not in NOT_TRANSLATED_YET}
    assert not forgotten, f"put these into _(), see docs/translating.md: {forgotten}"
    assert not (done := {name for name in NOT_TRANSLATED_YET if not found.get(name)}), f"take off NOT_TRANSLATED_YET: {done}"


def test_scripts_in_templates_do_not_use_the_functions_of_the_static_ones():
    found = [
        f"{path.name}:{number}"
        for path in (ROOT / "empulse/templates").rglob("*.html")
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"""(?<![\w.])tn?\(\s*["'`]""", line)
    ]
    assert not found, f"make translations does not see these, use {{{{ _(...) | tojson }}}}: {found}"


@pytest.mark.parametrize("header, expected", [
    ("", "en"), ("de-DE,de;q=0.9,en;q=0.8", "de"), ("en-US,en;q=0.9,de;q=0.8", "en"), ("fr,de;q=0.5", "de"), ("fr", "en"),
    ("en;q=0.2, DE;q=0.7", "de"), ("de;q=0,en;q=0.1", "en"), ("de;q=x", "en"), ("*", "en"),
])
def test_the_language_of_the_browser(header, expected):
    assert preferred_language(header) == expected


async def test_the_chosen_language_wins_over_the_browser(client):  # noqa: F811
    browser = {"Accept-Language": "de"}
    page = (await client.get("/", headers=browser)).text
    assert '<html lang="de"' in page and ">Tagebuch</a>" in page and "Vor %(num)s Tag hinzugef" in page
    answer = await client.put("/api/language?language=en", headers=ORIGIN)
    assert f"{LANGUAGE_COOKIE}=en" in answer.headers["set-cookie"]
    page = (await client.get("/", headers=browser)).text
    assert '<html lang="en"' in page and ">Diary</a>" in page
    assert (await client.put("/api/language?language=xx", headers=ORIGIN)).status_code == 400


async def test_the_login_page_is_in_the_language_of_the_browser(client, monkeypatch):  # noqa: F811
    client.cookies.clear()
    german = {"Accept-Language": "de"}
    monkeypatch.setattr("empulse.web.router.settings.auth_password", "")
    assert "Setze <code>AUTH_PASSWORD</code> oder" in (await client.get("/login", headers=german)).text
    monkeypatch.setattr("empulse.web.router.settings.auth_password", "testpass")
    page = (await client.get("/login?error=invalid", headers=german)).text
    assert "Benutzername oder Passwort ist falsch." in page and "Mit Emby anmelden" in page
    assert (await client.get("/login?error=nonsense", headers=german)).text.count("error-msg") == 0  # an unknown one says nothing


async def test_a_remembered_answer_is_not_given_in_another_language(client, monkeypatch):  # noqa: F811
    from fastapi.responses import JSONResponse

    monkeypatch.setattr("empulse.web.api.get_db", lambda: client._test_db)

    @cached_response
    async def answer():
        return JSONResponse(i18n.t("Unknown"))

    async def ask(language):
        i18n.set_language(language)
        return (await answer()).body.decode()

    assert [await ask(name) for name in ("en", "de", "en")] == ['"Unknown"', '"Unbekannt"', '"Unknown"']


async def test_a_remembered_query_has_no_language(db, german):
    @cached
    async def query(db):
        return i18n.t("Unknown")

    assert await query(db) == "Unknown", "or everyone would get the language of whoever asked first"
    assert i18n.language() == "de"


async def test_a_stream_that_cannot_be_stopped_says_so_in_the_language(client, monkeypatch):  # noqa: F811
    class Tracker:
        def get_all_sessions(self):
            return [{"session_key": "a", "emby_session_id": "b"}]

    class Refuses:
        async def stop_session(self, _):
            return False

    monkeypatch.setattr(client._transport.app.state, "state_tracker", Tracker(), raising=False)
    for emby, text in ((None, "Emby ist gerade nicht erreichbar."), (Refuses(), "Emby hat den Stream nicht beendet")):
        monkeypatch.setattr("empulse.web.api.client_for_server", lambda *_, emby=emby: emby)
        answer = await client.post("/api/sessions/a/stop", headers={**ORIGIN, "Accept-Language": "de"})
        assert answer.json()["error"].startswith(text)


def test_a_stream_without_a_name(german):
    assert SessionInfo(session_key="a").display_title == "Unbekannt"


async def test_error_pages_are_in_the_language_of_the_browser(client, monkeypatch):  # noqa: F811
    german = {"Accept-Language": "de"}
    assert "Seite nicht gefunden" in (await client.get("/nothing-here", headers=german)).text

    def fail(*_):
        raise RuntimeError

    monkeypatch.setattr("empulse.web.router.get_db", fail)
    client._transport.raise_app_exceptions = False
    answer = await client.get("/history", headers=german)
    assert answer.status_code == 500 and "Etwas ist schiefgelaufen" in answer.text


def test_numbers_and_dates(german):
    settings = {"timezone": "UTC", "date_format": "DD.MM.YYYY", "time_format": "24h"}
    day = "2026-05-08T14:30:00"
    assert [format_date(day, settings), format_date_short(day, settings)] == ["08.05.2026", "08.05."]
    assert [format_month(day, settings), format_last_seen(day, settings)] == ["Mai 2026", "8. Mai 2026 14:30"]
    assert [format_hours(9000), format_hours(7200), format_hours(3600 * 1234), format_size(3_200_000_000_000)] == ["2,5 h", "2 h", "1.234 h", "3,2 TB"]
    assert i18n.tn("Added %(num)s day ago", "Added %(num)s days ago", 2) == "Vor 2 Tagen hinzugefügt"
    assert i18n.t("") == ""


def test_numbers_and_dates_in_english():
    settings = {"timezone": "UTC", "time_format": "12h"}
    assert [format_month("2026-02-08T14:30:00", settings), format_last_seen("2026-02-08T14:30:00", settings)] == ["Feb 2026", "Feb 8, 2026 2:30 PM"]
    assert [format_hours(9000), format_hours(7200), format_hours(3600 * 1234), format_size(999)] == ["2.5 h", "2 h", "1,234 h", "999 B"]
