"""Take the pictures of the README from a demo with invented users and titles.

    uv run --locked --extra dev --with playwright==1.60.0 playwright install chromium
    uv run --locked --extra dev --with playwright==1.60.0 --with pillow==13.0.0 python tools/screenshots/run.py

Look at every picture before you commit it.
"""

import base64
import io

from PIL import Image
from playwright.sync_api import Browser, Page

from demo import ROOT, demo, sign_in
from titles import TITLES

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


def take(page: Page, base_url: str, path: str, name: str, scroll_to: str | None = None) -> None:
    page.goto(base_url + path, wait_until="networkidle")
    if scroll_to:
        page.get_by_text(scroll_to, exact=True).locator("xpath=ancestor::*[contains(@class, 'chart-card')]").evaluate(
            "card => scrollTo(0, card.getBoundingClientRect().top + scrollY - 95)")
    page.wait_for_timeout(2500)  # charts are animated, posters fade in
    # The cards of the active streams are replaced now and then, with images that are not drawn yet
    page.evaluate("Promise.all([...document.querySelectorAll('.now-playing-card img')].map(image => image.decode()))")
    page.screenshot(path=PICTURES / f"{name}.png")


def take_history(page: Page, base_url: str) -> None:
    """The history with the details of a video transcode."""
    page.goto(f"{base_url}/history", wait_until="networkidle")
    page.locator(".history-row", has=page.locator(".pm-dot[data-kind=VideoTranscode]")).nth(1).locator(".col-expand").click()  # the first one is still running
    page.locator(".detail-stream-tbl").wait_for()
    page.wait_for_timeout(1500)  # the poster
    # How many plays are above it depends on the time of day
    details = page.locator(".detail-stream-tbl").bounding_box()
    page.screenshot(path=PICTURES / "history.png", full_page=True,
                    clip={"x": 0, "y": 0, "width": 1440, "height": details["y"] + 100})


def take_diary(page: Page, base_url: str) -> None:
    """The diary of someone at a finished movie with a good poster, with entries on both sides of it."""
    page.goto(f"{base_url}/users/u0/diary", wait_until="networkidle")
    page.click("[data-type=Movie]")
    page.keyboard.press("ArrowLeft")
    while (page.inner_text(".diary-stage h2") not in ("Desert Gold", "Neon Rain", "Paper Lanterns", "Wolf Moon")
           or page.locator(".diary-stage .diary-stopped").count()):
        page.keyboard.press("ArrowLeft")
    page.click("[data-type='']")
    page.mouse.move(0, 0)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)  # the strip glides, the colours follow
    page.screenshot(path=PICTURES / "diary.png")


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
    PICTURES.mkdir(parents=True, exist_ok=True)
    with demo(WORK, draw_posters) as (browser, base_url):
        context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5, color_scheme="dark")
        sign_in(context, base_url)
        page = context.new_page()
        page.goto(base_url)
        page.wait_for_timeout(3000)  # the first poll
        page.evaluate("localStorage.removeItem('empulse-playback-import')")
        take_import(page, base_url)
        page.evaluate("localStorage.setItem('empulse-playback-import', 'closed')")
        take(page, base_url, "/", "dashboard")
        take(page, base_url, "/graphs", "graphs", scroll_to="Platform Stream Decisions")
        take(page, base_url, "/transcoding", "transcoding")
        take_history(page, base_url)
        take_diary(page, base_url)
        take_cleanup(page, base_url)
        take_review(page, base_url)


if __name__ == "__main__":
    main()
