"""Look at pages of this checkout: dark and light, desktop and phone, with invented data.

    uv run --locked --extra dev --with playwright==1.60.0 playwright install chromium
    uv run --locked --extra dev --with playwright==1.60.0 python tools/screenshots/look.py /graphs /history
    ... look.py /history --click ".history-row .col-expand"

The pictures are in build/look. Also reports errors of the page and content wider than the screen.
"""

import argparse
import re
import sys

from playwright.sync_api import TimeoutError

from demo import ROOT, demo, sign_in

WORK = ROOT / "build/look"
SCREENS = {"desktop": (1440, 900), "phone": (390, 844)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", help="such as /graphs")
    parser.add_argument("--click", action="append", default=[], metavar="SELECTOR", help="click the first match before the picture")
    args = parser.parse_args()
    problems = 0
    with demo(WORK) as (browser, base_url):
        for theme in ("dark", "light"):
            for screen, (width, height) in SCREENS.items():
                context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=theme)
                sign_in(context, base_url)
                for path in args.paths:
                    page = context.new_page()
                    found = []
                    page.on("pageerror", lambda error, found=found: found.append(f"error: {error}"))
                    response = page.goto(base_url + path, wait_until="networkidle")
                    if not response.ok:
                        found.append(f"status {response.status}")
                    for selector in args.click:
                        try:
                            page.locator(selector).first.click(timeout=3000)
                        except TimeoutError:
                            found.append(f"nothing to click: {selector}")
                    page.wait_for_timeout(1500)  # charts are animated
                    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                    if wide > 0:
                        found.append(f"{wide} px wider than the screen")
                    name = re.sub(r"\W+", "-", path).strip("-") or "dashboard"
                    picture = WORK / f"{name}-{theme}-{screen}.png"
                    page.screenshot(path=picture, full_page=True)
                    print(picture, *found, sep="  ")
                    problems += len(found)
                    page.close()
                context.close()
    return problems > 0


if __name__ == "__main__":
    sys.exit(main())
