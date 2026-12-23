"""Compression, browser caching and security headers."""

import os
import re
import shutil

import pytest

from empulse import app as app_mod
from empulse.db import history as history_db
from tests.test_cached_results import play_now
from tests.test_media_cache import emby  # noqa: F401
from tests.test_web import client  # noqa: F401


@pytest.mark.parametrize("path", ["/", "/history", "/api/history-table", "/api/charts/daily-plays?days=90", "/static/css/style.css"])
async def test_pages_data_and_styles_are_compressed(client, path):  # noqa: F811
    for _ in range(3):
        await history_db.insert_history(client._test_db, play_now())
    r = await client.get(path, headers={"Accept-Encoding": "gzip"})
    assert (r.status_code, r.headers["content-encoding"]) == (200, "gzip")
    assert "Accept-Encoding" in r.headers["vary"]
    plain = await client.get(path, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert len(r.text) == len(plain.text)


async def test_images_and_downloads_are_not_compressed(client, emby):  # noqa: F811
    emby.reply = ("image/jpeg", b"x" * 5000)
    for _ in range(30):
        await history_db.insert_history(client._test_db, play_now())
    for path in ("/api/img/42?w=300", "/api/export/history", "/api/export/history?format=json"):
        r = await client.get(path, headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200 and len(r.content) > 2000
        assert "content-encoding" not in r.headers


async def test_browsers_keep_an_asset_until_a_file_changes(client, tmp_path, monkeypatch):  # noqa: F811
    async def style():
        return re.search(r'"(/static/css/style\.css\?v=[^"]+)"', (await client.get("/")).text)[1]

    url = await style()
    r = await client.get(url)
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert await style() == url

    changed = shutil.copytree(app_mod.STATIC_DIR, tmp_path / "static")
    os.utime(changed / "css/style.css", (4e9, 4e9))
    monkeypatch.setattr(app_mod, "STATIC_DIR", changed)
    assert await style() != url


async def test_other_answers_are_not_kept_by_browsers(client):  # noqa: F811
    for path in ("/static/css/style.css", "/static/missing.css?v=1", "/history?v=1"):
        assert "immutable" not in (await client.get(path)).headers.get("cache-control", "")


@pytest.mark.parametrize("path, status", [
    ("/", 200), ("/static/js/app.js", 200), ("/nope", 404), ("/api/history/999", 405), ("/login", 200),
])
async def test_every_answer_has_the_security_headers(client, path, status):  # noqa: F811
    r = await client.get(path)
    assert r.status_code == status
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert r.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=(), payment=()"
    assert "strict-transport-security" not in r.headers
    nonce = re.search(r"'nonce-([^']+)'", r.headers["content-security-policy"])[1]
    assert set(re.findall(r'nonce="([^"]*)"', r.text)) <= {nonce}
    again = await client.get(path)
    assert nonce not in again.headers["content-security-policy"]


async def test_https_answers_demand_https(client):  # noqa: F811
    r = await client.get("https://test/login")
    assert r.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"


async def test_a_missing_asset_does_not_break_the_page(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app_mod, "STATIC_DIR", tmp_path)
    assert (await client.get("/login")).status_code == 200
