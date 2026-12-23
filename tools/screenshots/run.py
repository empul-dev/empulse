"""Take the pictures of the README from a demo with invented users and titles.

    uv run --locked --extra dev --with playwright==1.60.0 playwright install chromium
    uv run --locked --extra dev --with playwright==1.60.0 python tools/screenshots/run.py

Look at every picture before you commit it.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import Browser, Page, sync_playwright

from titles import TITLES

ROOT = Path(__file__).parent.parent.parent
WORK = ROOT / "build/screenshots"
PICTURES = ROOT / "docs/images"
EMBY, EMPULSE = "http://127.0.0.1:18097", "http://127.0.0.1:18190"
ENVIRONMENT = {
    **os.environ,
    "EMBY_URL": EMBY, "EMBY_API_KEY": "demo", "DB_PATH": str(WORK / "data/empulse.db"), "AUTH_PASSWORD": "demo",
    "SECRET_KEY": "demo-secret-demo-secret-demo-secret", "DISABLE_UPDATE_CHECK": "true",
    "API_RATE_LIMIT_PER_MINUTE": "100000", "DEMO_POSTERS": str(WORK / "posters"),
    "PYTHONPATH": f"{ROOT}{os.pathsep}{Path(__file__).parent}",
}
FONTS = (
    "https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Playfair+Display:ital,wght@1,800"
    "&family=Rubik+Mono+One&family=Cormorant+SC:wght@600&display=swap"
)


def draw_posters(browser: Browser) -> None:
    page = browser.new_page(viewport={"width": 600, "height": 900})
    for key, (*_, drawing) in TITLES.items():
        page.set_content(
            f'<link href="{FONTS}" rel="stylesheet"><body style="margin:0">'
            f'<svg width="600" height="900" viewBox="0 0 600 900">{drawing}</svg>'
        )
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(150)
        page.screenshot(path=WORK / f"posters/{key}.jpg", type="jpeg", quality=92)
    page.close()


def wait_for(url: str) -> None:
    for _ in range(100):
        try:
            httpx.get(url)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    sys.exit(f"{url} did not start")


def take(page: Page, path: str, name: str, scroll_to: str | None = None) -> None:
    page.goto(EMPULSE + path, wait_until="networkidle")
    if scroll_to:
        page.get_by_text(scroll_to, exact=True).locator("xpath=ancestor::*[contains(@class, 'chart-card')]").evaluate(
            "card => scrollTo(0, card.getBoundingClientRect().top + scrollY - 95)")
    page.wait_for_timeout(1500)  # charts are animated
    page.screenshot(path=PICTURES / f"{name}.png")


def take_history(page: Page) -> None:
    """The history with the details of a transcoded play."""
    page.goto(f"{EMPULSE}/history", wait_until="networkidle")
    page.locator(".history-row", has=page.locator(".pm-dot.transcode")).nth(1).locator(".col-expand").click()  # the first one is still running
    page.locator(".detail-stream-tbl").wait_for()
    page.wait_for_timeout(1500)  # the poster
    page.screenshot(path=PICTURES / "history.png")


def main() -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    for folder in (WORK / "posters", WORK / "data", PICTURES):
        folder.mkdir(parents=True, exist_ok=True)
    uvicorn = [sys.executable, "-m", "uvicorn", "--log-level", "warning"]
    servers = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        draw_posters(browser)
        subprocess.run([sys.executable, Path(__file__).with_name("seed.py")], env=ENVIRONMENT, cwd=WORK, check=True)
        try:
            servers.append(subprocess.Popen([*uvicorn, "demo_emby:app", "--port", "18097"], env=ENVIRONMENT, cwd=WORK))
            wait_for(EMBY)
            servers.append(subprocess.Popen(
                [*uvicorn, "--factory", "empulse.app:create_app", "--port", "18190"], env=ENVIRONMENT, cwd=WORK))
            wait_for(EMPULSE)
            page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5, color_scheme="dark")
            page.goto(f"{EMPULSE}/login")
            page.fill("input[type=password]", "demo")
            page.press("input[type=password]", "Enter")
            page.wait_for_url(f"{EMPULSE}/")
            page.wait_for_timeout(3000)  # the first poll
            page.evaluate("localStorage.setItem('empulse-review-banner', new Date().getFullYear())")  # only shown in winter
            take(page, "/", "dashboard")
            take(page, "/graphs", "graphs", scroll_to="Platform Stream Decisions")
            take_history(page)
        finally:
            for server in servers:
                server.terminate()


if __name__ == "__main__":
    main()
