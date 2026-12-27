"""Take the pictures of the README from a demo with invented users and titles.

    uv run --locked --extra dev --with playwright==1.60.0 playwright install chromium
    uv run --locked --extra dev --with playwright==1.60.0 --with pillow==13.0.0 python tools/screenshots/run.py

Look at every picture before you commit it.
"""

import base64
import io
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from PIL import Image
from playwright.sync_api import Browser, Page, sync_playwright

from titles import TITLES

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent.parent
WORK = ROOT / "build/screenshots"
PICTURES = ROOT / "docs/images"
FONTS = (
    "https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Playfair+Display:ital,wght@1,800"
    "&family=Rubik+Mono+One&family=Cormorant+SC:wght@600&display=swap"
)
CLIP = (7.2, 28.8)  # seconds of the video, on the cuts between scenes
CLIP_FPS = 12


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


def wait_for(server: subprocess.Popen, url: str) -> None:
    for _ in range(100):
        if server.poll() is not None:
            sys.exit(f"Server for {url} exited with status {server.returncode}")
        try:
            httpx.get(url, trust_env=False)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    sys.exit(f"{url} did not start")


def take(page: Page, base_url: str, path: str, name: str, scroll_to: str | None = None) -> None:
    page.goto(base_url + path, wait_until="networkidle")
    if scroll_to:
        page.get_by_text(scroll_to, exact=True).locator("xpath=ancestor::*[contains(@class, 'chart-card')]").evaluate(
            "card => scrollTo(0, card.getBoundingClientRect().top + scrollY - 95)")
    page.wait_for_timeout(2500)  # charts are animated, posters fade in
    page.screenshot(path=PICTURES / f"{name}.png")


def take_history(page: Page, base_url: str) -> None:
    """The history with the details of a transcoded play."""
    page.goto(f"{base_url}/history", wait_until="networkidle")
    page.locator(".history-row", has=page.locator(".pm-dot.transcode")).nth(1).locator(".col-expand").click()  # the first one is still running
    page.locator(".detail-stream-tbl").wait_for()
    page.wait_for_timeout(1500)  # the poster
    # How many plays are above it depends on the time of day
    details = page.locator(".detail-stream-tbl").bounding_box()
    page.screenshot(path=PICTURES / "history.png", full_page=True,
                    clip={"x": 0, "y": 0, "width": 1440, "height": details["y"] + 100})


def take_cleanup(page: Page, base_url: str) -> None:
    """The largest titles that nobody has used for a year."""
    page.goto(f"{base_url}/cleanup", wait_until="networkidle")
    page.locator(".cleanup-table").wait_for()
    page.screenshot(path=PICTURES / "cleanup.png", clip={"x": 0, "y": 0, "width": 1440, "height": 611})


def take_import(page: Page, base_url: str) -> None:
    """The plays that an import from Playback Reporting would add, as the dashboard shows them."""
    page.goto(base_url, wait_until="networkidle")
    page.locator(".import-timeline canvas").wait_for()
    page.wait_for_timeout(1500)  # the chart is animated
    page.locator(".import-timeline").screenshot(path=PICTURES / "import.png")


def take_review(page: Page, base_url: str) -> None:
    """A silent clip of the year in review, from the hours to the number one series."""
    page.goto(f"{base_url}/users/u0/review", wait_until="networkidle")
    page.evaluate("""async () => {
        const root = document.getElementById("review"), canvas = document.getElementById("review-canvas").cloneNode();
        const data = await loadReviewData(root.dataset.user, root.dataset.year, () => {});
        let copy;
        chooseReviewCopy({ value: "", addEventListener() {} }, next => { copy = next; });
        const film = createReviewFilm(canvas, data, copy);
        await film.load(() => {});
        const small = new OffscreenCanvas(360, 640), pen = small.getContext("2d");
        pen.imageSmoothingQuality = "high";
        window.clipFrame = async seconds => {
            film.draw(seconds);
            pen.drawImage(canvas, 0, 0, 360, 640);
            const bytes = new Uint8Array(await (await small.convertToBlob()).arrayBuffer());
            return btoa(Array.from(bytes, byte => String.fromCharCode(byte)).join(""));
        };
    }""")
    start, end = CLIP
    frames = [
        Image.open(io.BytesIO(base64.b64decode(page.evaluate("clipFrame", start + i / CLIP_FPS)))).convert("RGB")
        for i in range(int((end - start) * CLIP_FPS))
    ]
    frames[0].save(
        PICTURES / "year-in-review.webp", save_all=True, append_images=frames[1:], duration=round(1000 / CLIP_FPS),
        loop=0, quality=60, method=4,
    )


def main() -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    for folder in (WORK / "posters", WORK / "data", PICTURES):
        folder.mkdir(parents=True, exist_ok=True)
    uvicorn = [sys.executable, "-m", "uvicorn", "--log-level", "warning"]
    servers = []
    with socket.socket() as emby_socket, socket.socket() as empulse_socket, sync_playwright() as playwright:
        for listener in (emby_socket, empulse_socket):
            listener.bind(("127.0.0.1", 0))
        emby_url = f"http://127.0.0.1:{emby_socket.getsockname()[1]}"
        base_url = f"http://127.0.0.1:{empulse_socket.getsockname()[1]}"
        environment = {
            **os.environ,
            "EMBY_URL": emby_url, "EMBY_API_KEY": "demo", "DB_PATH": str(WORK / "data/empulse.db"), "AUTH_PASSWORD": "demo",
            "SECRET_KEY": "demo-secret-demo-secret-demo-secret", "DISABLE_UPDATE_CHECK": "true",
            "API_RATE_LIMIT_PER_MINUTE": "100000", "DEMO_POSTERS": str(WORK / "posters"),
            "PYTHONPATH": f"{ROOT}{os.pathsep}{SCRIPT_DIR}",
        }
        browser = playwright.chromium.launch(channel="chromium")  # unlike the headless shell, it draws WebGL on the GPU
        draw_posters(browser)
        subprocess.run([sys.executable, SCRIPT_DIR / "seed.py"], env=environment, cwd=WORK, check=True)
        try:
            for listener, url, app in (
                (emby_socket, emby_url, ["demo_emby:app"]),
                (empulse_socket, base_url, ["--factory", "empulse.app:create_app"]),
            ):
                fd = listener.fileno()
                server = subprocess.Popen(
                    [*uvicorn, *app, "--fd", str(fd)], env=environment, cwd=WORK, pass_fds=(fd,)
                )
                servers.append(server)
                wait_for(server, url)
            page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5, color_scheme="dark")
            page.goto(f"{base_url}/login")
            page.fill("input[type=password]", "demo")
            page.press("input[type=password]", "Enter")
            page.wait_for_url(f"{base_url}/")
            page.wait_for_timeout(3000)  # the first poll
            page.evaluate("localStorage.setItem('empulse-review-banner', new Date().getFullYear())")  # only shown in winter
            take_import(page, base_url)
            page.evaluate("localStorage.setItem('empulse-playback-import', 'closed')")
            take(page, base_url, "/", "dashboard")
            take(page, base_url, "/graphs", "graphs", scroll_to="Platform Stream Decisions")
            take_history(page, base_url)
            take_cleanup(page, base_url)
            take_review(page, base_url)
        finally:
            for server in servers:
                if server.poll() is None:
                    server.terminate()
                server.wait()


if __name__ == "__main__":
    main()
