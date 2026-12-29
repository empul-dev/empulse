"""Look at pages of this checkout: dark and light, desktop and phone, with invented data.

    uv run --locked --extra dev --with playwright==1.60.0 playwright install chromium
    uv run --locked --extra dev --with playwright==1.60.0 python tools/screenshots/look.py /graphs /history
    ... look.py /history --click ".history-row .col-expand"
    ... look.py / --language de
    ... look.py /unwatched --user Jonas      as one of the users, who is no admin
    ... look.py /login --user ""             without signing in
    ... look.py / /graphs --longer 40    every text 40 % longer, to find where a translation would not fit

The pictures are in build/look, or in --out, which is emptied first. Also reports errors of the page and content wider than the screen.
"""

import argparse
import re
import sys
from pathlib import Path

from playwright.sync_api import TimeoutError

from demo import ROOT, demo, sign_in

WORK = ROOT / "build/look"
# Makes every text longer, and returns those that are cut off or leave their box only since then
LENGTHEN = """percent => {
    const texts = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const node = walker.currentNode, parent = node.parentElement;
        if (/\\p{L}{2}/u.test(node.data) && !parent.closest('script, style, svg, option') && parent.getClientRects().length) texts.push(node);
    }
    const problem = node => {
        const range = document.createRange();
        range.selectNodeContents(node);
        const text = range.getBoundingClientRect();
        for (let box = node.parentElement; box && box !== document.body; box = box.parentElement) {
            const style = getComputedStyle(box), edge = box.getBoundingClientRect();
            if (style.display === 'inline') continue;
            if (style.textOverflow === 'ellipsis' || /auto|scroll/.test(style.overflowX)) return '';
            const leaves = text.right > edge.right + 1 || text.left < edge.left - 1 || text.bottom > edge.bottom + 3;
            if (leaves && style.overflowX !== 'visible') return 'cut off';
            if (leaves && (style.borderRightWidth !== '0px' || style.backgroundColor !== 'rgba(0, 0, 0, 0)')) return 'leaves its box';
        }
        return '';
    };
    const before = texts.map(problem), names = texts.map(node => node.data.trim().slice(0, 40));
    for (const node of texts) {
        const words = node.data.trim();
        node.data = node.data.replace(words, words + 'n'.repeat(Math.max(1, Math.round(Math.min(words.length, 60) * percent / 100))));
    }
    dispatchEvent(new Event('resize'));
    return [...new Set(texts.map((node, i) => {
        const now = problem(node), parent = node.parentElement;
        return now && !before[i] ? `${now}: "${names[i]}" (${parent.localName}.${parent.className})` : '';
    }).filter(Boolean))];
}"""
SCREENS = {"desktop": (1440, 900), "phone": (390, 844)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", help="such as /graphs")
    parser.add_argument("--click", action="append", default=[], metavar="SELECTOR", help="click the first match before the picture")
    parser.add_argument("--language", default="en", help="such as de")
    parser.add_argument("--longer", type=int, default=0, metavar="PERCENT", help="make every text longer")
    parser.add_argument("--user", metavar="NAME", help="instead of the admin, empty for nobody")
    parser.add_argument("--theme", choices=("dark", "light"), help="only this one")
    parser.add_argument("--width", type=int, help="only this wide, instead of desktop and phone")
    parser.add_argument("--out", type=Path, default=WORK, help="for several runs at the same time")
    args = parser.parse_args()
    work = args.out.resolve()
    if work.exists() and any(work.iterdir()) and not (work / "data").is_dir():
        parser.error(f"{work} has other files, which would be deleted")
    screens = {f"{args.width}px": (args.width, 900)} if args.width else SCREENS
    problems = 0
    with demo(work) as (browser, base_url):
        for theme in [args.theme] if args.theme else ("dark", "light"):
            for screen, (width, height) in screens.items():
                context = browser.new_context(
                    viewport={"width": width, "height": height}, color_scheme=theme, locale=args.language,
                )
                if args.user != "":
                    sign_in(context, base_url, args.user or "")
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
                    if args.longer:
                        found += page.evaluate(LENGTHEN, args.longer)
                    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                    if wide > 0:
                        found.append(f"{wide} px wider than the screen")
                    name = re.sub(r"\W+", "-", path).strip("-") or "dashboard"
                    picture = work / f"{name}-{theme}-{screen}.png"
                    page.screenshot(path=picture, full_page=True)
                    print(picture, *found, sep="  ")
                    problems += len(found)
                    page.close()
                context.close()
    return problems > 0


if __name__ == "__main__":
    sys.exit(main())
