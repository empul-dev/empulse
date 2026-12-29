"""Texts in other languages: complete translations, and no language that gets into the answer for someone else."""

import html
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

from empulse import i18n
from empulse.connections import ServerStatus
from empulse.db import history as history_db
from empulse.db.cached import cached
from empulse.emby.client import describe_problem
from empulse.emby.server import UnknownServerError
from empulse.formatting import derive_transcode_summary, format_date, format_date_short, format_hours, format_last_seen, format_month, format_size
from empulse.models import SessionInfo
from empulse.safe_write import ChangeError
from empulse.update_checker import UpdateChecker
from empulse.web.api import cached_response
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


def _fixed_texts(template: str) -> list[str]:
    """What a reader sees of a template, or hears, that is not in _(). Texts in its scripts are not found."""
    rest = re.sub(r"\{#.*?#\}|<(script|style|svg)\b.*?</\1>", "", template, flags=re.S)
    rest = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "\0", rest, flags=re.S)
    found = re.findall(r'\b(?:title|aria-label|placeholder|alt)="([^"]*)"', rest) + re.split(r"<[^>]*>|\0", rest)
    same_everywhere = r"&\w+;|\b(Empulse|CSV|JSON|IMDb|TMDB|kbps|fps|kHz)\b"
    words = (" ".join(re.sub(same_everywhere, "", text).split()) for text in found)
    return [text for text in words if re.search(r"[^\W\d_]{2}", text) and not text.startswith("/")]  # an address


def test_templates_have_no_fixed_texts():
    templates = ROOT / "empulse/templates"
    found = {str(path.relative_to(templates)): _fixed_texts(path.read_text()) for path in templates.rglob("*.html")}
    forgotten = {name: texts for name, texts in found.items() if texts}
    assert not forgotten, f"put these into _(), see docs/translating.md: {forgotten}"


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
async def test_the_language_of_the_browser(client, header, expected):  # noqa: F811
    assert f'<html lang="{expected}"' in (await client.get("/", headers={"Accept-Language": header})).text


async def test_a_page_has_all_texts_in_its_language(client):  # noqa: F811
    page = (await client.get("/", headers={"Accept-Language": "de"})).text
    assert '<html lang="de"' in page and ">Tagebuch</a>" in page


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


async def _play(db, **fields):
    await history_db.insert_history(db, {
        "session_key": "s1", "user_id": "ann", "user_name": None, "client": "Emby Web", "device_name": "Laptop", "item_id": "heat",
        "item_name": "Heat", "item_type": "Movie", "started_at": "2026-05-08T14:30:00", "stopped_at": "2026-05-08T16:35:00",
        "duration_seconds": 7500, "percent_complete": 87.5, "paused_seconds": 300, "play_method": "Transcode",
        "stream_info": json.dumps({
            "video": {"codec": "HEVC", "height": 2160, "width": 3840, "framerate": 59.9, "bit_depth": 10},
            "audio": {"codec": "DTS", "channels": 6, "sample_rate": 44100},
            "transcode": {"is_video_direct": False, "is_audio_direct": False, "video_codec": "H264", "height": 1080, "width": 1920,
                          "audio_codec": "AAC", "audio_channels": 2, "reasons": ["VideoCodecNotSupported"]},
        }), **fields,
    })


def _text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<script.*?</script>|<[^>]*>", " ", page, flags=re.S)).split())


async def test_the_history_and_its_details(client):  # noqa: F811
    await _play(client._test_db)
    german = {"Accept-Language": "de"}
    table = _text((await client.get("/api/history-table", headers=german)).text)
    assert "Datum" in table and "Unbekannt" in table and "2 h 5 min" in table
    details = _text((await client.get("/api/history-detail/1", headers=german)).text)
    for text in ("87,5%", "Pausiert 5 min", "Video-Codec nicht unterstützt", "Video: HEVC → H264, Verkleinert 2160p → 1080p",
                 "Audio: DTS → AAC, Downmix 6 → 2 Kanäle", "59,9 fps", "10 Bit → Unbekannt", "44,1 kHz", "Video Transkodierung"):
        assert text in details, text
    assert "nicht gefunden" in (await client.get("/api/history-detail/99", headers=german)).text
    assert "Keine Einträge" in (await client.get("/api/history-table?search=zzz", headers=german)).text
    english = _text((await client.get("/api/history-detail/1")).text)
    for text in ("87.5%", "Paused 5 mins", "Downscale 2160p → 1080p", "Downmix 6 → 2ch", "59.9 fps", "10-bit → Unknown", "44.1 kHz"):
        assert text in english, text


async def test_a_user_without_a_name_and_the_question_before_deleting(client):  # noqa: F811
    db = client._test_db
    await _play(db, user_id="ben", user_name='B"en')
    await db.execute("INSERT INTO users (emby_user_id, username, presence) VALUES ('ben', 'B\"en', 'removed')")
    await db.commit()
    page = (await client.get("/users", headers={"Accept-Language": "de"})).text
    question, = re.findall(r'data-question="([^"]*)"', page)
    assert html.unescape(question) == 'Alle Daten von B"en aus Empulse löschen? Auch 1 Wiedergabe verschwindet aus der Statistik.'


async def test_why_data_was_not_deleted(client, monkeypatch):  # noqa: F811
    class Refuses:
        async def delete(self, _):
            raise ChangeError(i18n.mark("Still streaming. Try again later."))

    monkeypatch.setattr(client._transport.app.state, "removed_users", Refuses(), raising=False)
    answer = await client.delete("/api/users/ben", headers={**ORIGIN, "Accept-Language": "de"})
    assert (answer.status_code, answer.json()["error"]) == (409, "Es läuft noch ein Stream. Versuche es später noch einmal.")


async def test_the_diary_of_someone_else(client):  # noqa: F811
    await client._test_db.execute("INSERT INTO users (emby_user_id, username) VALUES ('ann', 'Ann <b>'), ('ben', NULL)")
    await client._test_db.commit()
    german = {"Accept-Language": "de"}
    page = (await client.get("/users/ann/diary", headers=german)).text
    assert "<title>Tagebuch von Ann &lt;b&gt; — Empulse</title>" in page
    assert "<h1>Tagebuch <span>von Ann &lt;b&gt;</span></h1>" in page
    assert "Tagebuch von Unbekannt" in (await client.get("/users/ben/diary", headers=german)).text
    assert "<h1>Diary <span>of Ann &lt;b&gt;</span></h1>" in (await client.get("/users/ann/diary")).text


async def test_why_a_database_is_not_restored(client, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr("empulse.web.api.settings.db_path", str(tmp_path / "empulse.db"))
    answer = await client.post("/api/restore", files={"file": ("a.db", b"nothing")}, headers={**ORIGIN, "Accept-Language": "de"})
    assert answer.json()["error"] == "Das ist keine gültige SQLite-Datenbank"


async def test_why_the_check_for_updates_failed(client, monkeypatch):  # noqa: F811
    checker = UpdateChecker("0.2.29")
    monkeypatch.setattr(client._transport.app.state, "update_checker", checker, raising=False)
    monkeypatch.setattr("empulse.web.api.settings.disable_update_check", False)
    transport = httpx.MockTransport(lambda request: httpx.Response(403, request=request))
    github = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr("empulse.update_checker.httpx.AsyncClient", lambda **_: github)
    page = _text((await client.post("/api/update-check", headers={**ORIGIN, "Accept-Language": "de"})).text)
    assert "Die Suche nach Updates ist fehlgeschlagen" in page and "GitHub hat mit Status 403 geantwortet." in page


class _Service:
    """A service of the settings that gives this answer, or raises this error, whatever it is asked."""

    def __init__(self, answer):
        self._answer = answer

    def __getattr__(self, _):
        async def answer(*_):
            if isinstance(self._answer, Exception):
                raise self._answer
            return self._answer
        return answer


async def _ask_service(client, monkeypatch, name, answer, method, path):  # noqa: F811
    monkeypatch.setattr(client._transport.app.state, name, _Service(answer), raising=False)
    return _text((await client.request(method, path, headers={**ORIGIN, "Accept-Language": "de"})).text)


@pytest.mark.parametrize("service, method, path", [
    ("linked_users", "POST", "/api/linked-users"), ("linked_users", "DELETE", "/api/linked-users/ann"),
    ("play_time_repair", "POST", "/api/play-time/repairs"), ("play_time_repair", "POST", "/api/play-time/repairs/1/undo"),
    ("playback_import", "GET", "/api/playback-import/check"), ("playback_import", "POST", "/api/playback-import/imports"),
    ("playback_import", "DELETE", "/api/playback-import/imports"),
])
async def test_why_a_change_in_the_settings_failed(client, monkeypatch, service, method, path):  # noqa: F811
    monkeypatch.setattr("empulse.web.linked_users.database.get_db", lambda: client._test_db)
    error = ChangeError(i18n.mark("Emby answered with status %(status)s.", status=503))
    assert "Emby hat mit Status 503 geantwortet." in await _ask_service(client, monkeypatch, service, error, method, path)


async def test_the_problem_of_a_server_in_the_settings(client, monkeypatch):  # noqa: F811
    class Connections:
        clients = [None]
        names = {}
        are_several = False

        async def test(self, _):
            pass

        async def status(self):
            return [ServerStatus("unreachable", "", "http://emby", "", i18n.mark("Emby answered with status %(status)s.", status=503), 0)]

    monkeypatch.setattr(client._transport.app.state, "connections", Connections(), raising=False)
    answer = await client.post("/api/servers/0/test", headers={**ORIGIN, "Accept-Language": "de"})
    assert "Unbekannt http://emby – Nicht erreichbar Emby hat mit Status 503 geantwortet." in _text(answer.text)


@pytest.mark.parametrize("library_type, search, expected", [
    ("movies", "", "Jeder Film in Mine ist schon in deinem Verlauf."), ("tvshows", "x", "Keine ungesehene Serie passt zu deinen Filtern."),
    ("music", "", "Jeder Musiktitel in Mine ist schon in deinem Verlauf."), (None, "", "Alles in deinen Bibliotheken ist schon in deinem Verlauf."),
])
async def test_nothing_unwatched(client, monkeypatch, library_type, search, expected):  # noqa: F811
    class Emby:
        base_url, problem = "http://emby", None

        def owns(self, _):
            return True

        async def get_catalog(self, *_, **__):
            return []

    async def nothing(*_):
        return []

    monkeypatch.setattr(client._transport.app.state, "emby_client", Emby(), raising=False)
    monkeypatch.setattr("empulse.web.unwatched.emby_cache.get_catalog", nothing)
    library = ""
    if library_type:
        library = "lib"
        await client._test_db.execute(
            "INSERT INTO libraries (emby_library_id, name, library_type) VALUES ('lib', 'Mine', ?)", [library_type])
        await client._test_db.commit()
    answer = await client.get(f"/api/unwatched-table?library_id={library}&search={search}", headers={"Accept-Language": "de"})
    assert expected in _text(answer.text)


def test_channels_in_german(german):
    stream = {"audio": {"codec": "AAC", "channels": 2}, "transcode": {"audio_codec": "AAC", "audio_channels": 1}}
    assert [part["text"] for part in derive_transcode_summary(stream)][-1] == "Audio: Downmix 2 → 1 Kanal"


def test_a_refused_deletion_keeps_its_values(german):
    error = ChangeError(i18n.mark("Emby answered with status %(status)s.", status=503))
    assert i18n.t(i18n.message_of(error)) == "Emby hat mit Status 503 geantwortet."


def test_a_problem_that_is_kept_can_be_shown_in_every_language(german):
    answer = httpx.Response(503, request=httpx.Request("GET", "http://emby"))
    problem = describe_problem(httpx.HTTPStatusError("", request=answer.request, response=answer))
    assert problem == "Emby answered with status 503.", "the log is English"
    assert i18n.t(problem) == "Emby hat mit Status 503 geantwortet."
    outer = describe_problem(UnknownServerError(i18n.mark(
        "Its earlier plays could not be taken over, so it is not connected. %(reason)s", reason=i18n.Message("Still streaming. Try again later."))))
    assert i18n.t(outer).endswith("deshalb ist er nicht verbunden. Es läuft noch ein Stream. Versuche es später noch einmal.")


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


async def test_the_texts_of_the_scripts_are_a_file_that_browsers_keep(client):  # noqa: F811
    page = (await client.get("/history", headers={"Accept-Language": "de"})).text
    url = re.search(r'src="(/static/texts-de\.js\?v=\w+)"', page)[1]
    script = await client.get(url)
    assert "Vor %(num)s Tag hinzugefügt" in script.text
    assert "immutable" in script.headers["cache-control"] and "javascript" in script.headers["content-type"]
    assert "texts-" not in (await client.get("/history", headers={"Accept-Language": "en"})).text
    assert (await client.get("/static/texts-xx.js?v=1")).status_code == 404


async def test_a_page_has_the_language_of_each_request_in_turn(client):  # noqa: F811
    for language, title in (("de", "Verlauf"), ("en", "History"), ("de", "Verlauf")):
        assert title in _text((await client.get("/history", headers={"Accept-Language": language})).text)


@pytest.mark.parametrize("path, has_charts", [("/", True), ("/graphs", True), ("/transcoding", True), ("/history", False), ("/settings", False)])
async def test_only_pages_with_charts_load_their_library(client, path, has_charts):  # noqa: F811
    assert ("chart.umd" in (await client.get(path)).text) is has_charts
