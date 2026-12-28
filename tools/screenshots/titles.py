"""Invented titles and their posters, so that no picture shows a real film or its artwork."""

STARS = "".join(
    f'<circle cx="{i * 137 % 600}" cy="{i * 89 % 520}" r="{1 + i % 3 * 0.6}" fill="#fff" opacity="{0.3 + i % 5 * 0.12}"/>'
    for i in range(90)
)


def text(y: int, words: str, font: str, size: int, color: str, extra: str = "") -> str:
    return (
        f'<text x="300" y="{y}" text-anchor="middle" font-family="{font}" font-size="{size}" fill="{color}" {extra}>'
        f"{words}</text>"
    )


def fill(top: str, bottom: str) -> str:
    return (
        f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{top}"/>'
        f'<stop offset="1" stop-color="{bottom}"/></linearGradient></defs><rect width="600" height="900" fill="url(#bg)"/>'
    )


WINDOWS = "".join(
    f'<rect x="{60 + x * 110}" y="{520 + y * 92 - x * 30}" width="58" height="56"'
    f' fill="{"#ffc94d" if (x * 3 + y * 5) % 7 == 0 else "#2a2e3a"}"/>'
    for x in range(5) for y in range(4)
)
TREES = "".join(
    f'<path d="M{x} {620 - h}l{w} {h}h-{2 * w}Z" fill="#5e7482" opacity="{o}"/>'
    for x, h, w, o in ((70, 240, 50, 0.35), (170, 300, 60, 0.5), (520, 320, 64, 0.55), (430, 220, 46, 0.3))
)
RAIN = "".join(
    f'<path d="M{i * 71 % 640} {i * 113 % 900}l-14 60" stroke="{"#ff4fa3" if i % 2 else "#39e6ff"}" stroke-width="4" opacity=".6"/>'
    for i in range(60)
)
WAVES = "".join(
    f'<path d="M0 {420 + i * 70}q75 -50 150 0t150 0t150 0t150 0V900H0Z" fill="#0b6e8f" opacity="{0.25 + i * 0.12}"/>'
    for i in range(6)
)
BOARD = "".join(
    f'<rect x="{x * 100}" y="{300 + y * 100}" width="100" height="100" fill="{"#e9dcc3" if (x + y) % 2 else "#3b2a20"}"/>'
    for x in range(6) for y in range(6)
)
RINGS = "".join(f'<circle cx="300" cy="380" r="{40 + i * 45}" fill="none" stroke="#7df0c3" stroke-width="5" opacity="{1 - i * 0.15}"/>' for i in range(6))

# ID: (title, type, year, minutes, drawing)
TITLES = {
    "101": ("Northern Light", "Series", 2023, 47, fill("#04121f", "#0d3b4a") + STARS
        + '<path d="M-40 420C120 260 220 480 360 300S560 220 660 300V90C540 60 460 200 340 130S100 120 -40 230Z" fill="#5effb1" opacity=".55" style="filter:blur(18px)"/>'
        + '<path d="M0 620L140 430 230 540 340 380 470 560 540 490 600 570V900H0Z" fill="#071c28"/><path d="M0 720L200 600 380 700 600 610V900H0Z" fill="#030d14"/>'
        + text(780, "Northern", "Cormorant SC", 104, "#e9fff6") + text(860, "Light", "Cormorant SC", 104, "#e9fff6")),
    "102": ("Harbor Lane 9", "Series", 2021, 52, '<rect width="600" height="900" fill="#e8432d"/><path d="M0 900V430L600 250V900Z" fill="#14161c"/>'
        + WINDOWS + text(160, "HARBOR", "Bebas Neue", 180, "#14161c") + text(300, "LANE 9", "Bebas Neue", 180, "#fff3e2")),
    "103": ("Last Orbit", "Series", 2025, 58, '<rect width="600" height="900" fill="#0a0714"/>' + STARS
        + '<circle cx="300" cy="420" r="190" fill="#e2683c"/><circle cx="360" cy="470" r="190" fill="#3a0d2b" opacity=".45"/><ellipse cx="300" cy="420" rx="290" ry="56" fill="none" stroke="#ffe3bd" stroke-width="10" transform="rotate(-18 300 420)" stroke-dasharray="700 420" stroke-dashoffset="-40"/>'
        + text(760, "LAST", "Bebas Neue", 120, "#fff", 'letter-spacing="18"') + text(860, "ORBIT", "Bebas Neue", 120, "#ffb36b", 'letter-spacing="10"')),
    "104": ("Year of Lemons", "Series", 2024, 26, '<rect width="600" height="900" fill="#7ed0f0"/><rect y="620" width="600" height="280" fill="#fff7e0"/><ellipse cx="300" cy="440" rx="200" ry="160" fill="#ffd92e"/><path d="M130 360q-60-90 30-130q50 60 20 120Z" fill="#3f9d4a"/><circle cx="240" cy="420" r="15" fill="#222"/><circle cx="350" cy="420" r="15" fill="#222"/><path d="M245 480q50 52 104 0" stroke="#222" stroke-width="10" fill="none" stroke-linecap="round"/>'
        + text(735, "YEAR OF", "Rubik Mono One", 60, "#222") + text(825, "LEMONS", "Rubik Mono One", 88, "#e5493a")),
    "105": ("Cold Front", "Series", 2022, 44, fill("#c8d6df", "#f6f9fa") + TREES
        + '<path d="M290 900L306 560h10L420 900Z" fill="#fff"/><circle cx="313" cy="572" r="9" fill="#111"/><path d="M304 650l8-72 10 72Z" fill="#111"/><path d="M313 700q30 60 10 200h-24q22-120 0-200Z" fill="#a4161a"/>'
        + text(150, "Cold Front", "Playfair Display", 112, "#17232b", 'font-style="italic"')),
    "106": ("The Night Bakery", "Series", 2026, 31, fill("#2a1636", "#7a2f3f") + '<circle cx="450" cy="170" r="70" fill="#ffe6b0"/><path d="M110 560q0-190 190-190t190 190v60H110Z" fill="#e0a45c"/><path d="M190 420l50 110M290 390l30 130M390 420l10 110" stroke="#a5682c" stroke-width="16" stroke-linecap="round"/>'
        + text(745, "The Night", "Playfair Display", 92, "#ffe6b0", 'font-style="italic"') + text(840, "Bakery", "Playfair Display", 92, "#ffe6b0", 'font-style="italic"')),
    "201": ("Neon Rain", "Movie", 2024, 118, fill("#12052b", "#3a0a52") + RAIN + '<path d="M120 900V420h90v-90h110v150h80V380h100v520Z" fill="#0a0318"/>'
        + text(200, "NEON", "Bebas Neue", 210, "#39e6ff") + text(330, "RAIN", "Bebas Neue", 140, "#ff4fa3", 'letter-spacing="26"')),
    "202": ("Below the Wave", "Movie", 2022, 104, fill("#f7d9a8", "#f08a5d") + '<circle cx="300" cy="330" r="110" fill="#fff3d6"/>' + WAVES
        + text(770, "Below", "Playfair Display", 100, "#fff", 'font-style="italic"') + text(855, "the Wave", "Playfair Display", 86, "#fff", 'font-style="italic"')),
    "203": ("Desert Gold", "Movie", 2019, 131, fill("#f5b642", "#d9622b") + '<circle cx="420" cy="230" r="80" fill="#fff0c4"/><path d="M0 560Q200 380 420 540T600 500V900H0Z" fill="#a83f1d"/><path d="M0 700Q260 560 600 720V900H0Z" fill="#5c1f14"/>'
        + text(810, "DESERT GOLD", "Bebas Neue", 118, "#ffe2a0")),
    "204": ("Checkmate in Six", "Movie", 2023, 97, '<rect width="600" height="900" fill="#b3261e"/>' + BOARD + '<path d="M240 780h120l-25-60 15-190q50-40 20-90l-70-60-70 60q-30 50 20 90l15 190Z" fill="#b3261e"/>'
        + text(130, "CHECKMATE", "Rubik Mono One", 66, "#fff3e2") + text(230, "IN SIX", "Rubik Mono One", 84, "#fff3e2")),
    "205": ("Echo Sounder", "Movie", 2025, 112, fill("#021b1a", "#063b37") + RINGS + '<circle cx="300" cy="380" r="16" fill="#7df0c3"/>'
        + text(790, "ECHO", "Bebas Neue", 150, "#dffff2", 'letter-spacing="24"') + text(860, "SOUNDER", "Bebas Neue", 76, "#7df0c3", 'letter-spacing="20"')),
    "206": ("Wolf Moon", "Movie", 2021, 108, fill("#0d1330", "#27315f") + STARS + '<circle cx="300" cy="360" r="190" fill="#f3ead2"/><path d="M190 720q10-150 80-210l-10-90 60 60q70 20 110 60l-60 20q0 90 40 160Z" fill="#0a0e22"/><path d="M0 700q300-60 600 0V900H0Z" fill="#0a0e22"/>'
        + text(835, "Wolf Moon", "Cormorant SC", 108, "#f3ead2")),
    "207": ("Road to Nowhere Else", "Movie", 2020, 101, fill("#87d3e8", "#f9e7c0") + '<rect y="520" width="600" height="380" fill="#d98f4e"/><path d="M270 520h60L520 900H80Z" fill="#3b3b44"/><path d="M296 540h8l4 60h-16ZM292 640h16l6 90h-28ZM284 780h32l10 120h-52Z" fill="#ffe066"/>'
        + text(150, "ROAD TO", "Rubik Mono One", 72, "#28343c") + text(245, "NOWHERE", "Rubik Mono One", 80, "#d1432f") + text(330, "ELSE", "Rubik Mono One", 72, "#28343c")),
    "208": ("Five Past Midnight", "Movie", 2026, 94, '<rect width="600" height="900" fill="#f2c230"/><circle cx="300" cy="400" r="220" fill="#17171c"/><path d="M300 400V240M300 400L365 262" stroke="#f2c230" stroke-width="18" stroke-linecap="round"/><circle cx="300" cy="400" r="16" fill="#f2c230"/>'
        + text(740, "FIVE PAST", "Bebas Neue", 118, "#17171c") + text(845, "MIDNIGHT", "Bebas Neue", 130, "#17171c")),
    "209": ("Paper Lanterns", "Movie", 2018, 89, fill("#1a1033", "#52234f") + "".join(f'<ellipse cx="{x}" cy="{y}" rx="{r}" ry="{r * 1.25}" fill="#ff9d4d" opacity=".9"/><ellipse cx="{x}" cy="{y}" rx="{r * 0.5}" ry="{r * 1.25}" fill="#ffd08a"/>' for x, y, r in ((150, 200, 60), (420, 140, 44), (330, 370, 82), (110, 480, 40), (500, 440, 54), (250, 590, 34)))
        + text(765, "Paper", "Cormorant SC", 110, "#ffe6c2") + text(855, "Lanterns", "Cormorant SC", 110, "#ffe6c2")),
}

FONTS = ("Bebas Neue", "Playfair Display", "Cormorant SC")
PALETTES = (  # background, shape, letters
    ("#0f3d3e", "#e2dcc8", "#f0a35e"), ("#7a1f1f", "#f2b880", "#fff1dc"), ("#1c2b4a", "#86a8cf", "#f4f1e8"), ("#e8c547", "#5c80bc", "#30323d"),
    ("#4d2a1c", "#c9783d", "#f7e3c8"), ("#d8dfe6", "#7d98a1", "#1c2321"), ("#3a5a40", "#a3b18a", "#f1f3e6"), ("#0b0c10", "#45a29e", "#e8fbf9"),
)


def simple(i: int, name: str) -> str:
    """A poster of one of five patterns, for titles that only add variety."""
    back, shape, ink = PALETTES[i % len(PALETTES)]
    drawing = (
        f'<circle cx="300" cy="360" r="210" fill="{shape}"/><circle cx="380" cy="300" r="160" fill="{back}"/>',
        "".join(f'<rect x="{40 + n * 90}" y="{120 + (n * 67 + i * 40) % 200}" width="58" height="{420 - n * 53 % 160}" fill="{shape}" opacity="{0.5 + n * 0.08}"/>' for n in range(6)),
        f'<path d="M0 560L170 250L300 430L430 160L600 520V600H0Z" fill="{shape}"/><circle cx="150" cy="150" r="56" fill="{ink}"/>',
        "".join(f'<path d="M-20 {150 + n * 75}Q150 {80 + n * 75} 300 {150 + n * 75}T620 {150 + n * 75}" stroke="{shape}" stroke-width="26" fill="none" opacity="{0.35 + n * 0.1}"/>' for n in range(6)),
        f'<path d="M190 600V260a110 110 0 0 1 220 0V600Z" fill="{shape}"/><circle cx="372" cy="420" r="13" fill="{back}"/>',
    )[i % 5]
    words = name.split()
    half = (len(words) + 1) // 2
    lines = [line for line in (" ".join(words[:half]), " ".join(words[half:])) if line]
    size = min(150, 1000 // max(map(len, lines)))
    letters = "".join(text(860 - (len(lines) - 1 - n) * int(size * 0.95), line, FONTS[i % 3], size, ink) for n, line in enumerate(lines))
    return f'<rect width="600" height="900" fill="{back}"/>{drawing}{letters}'


for i, (name, kind, year, minutes) in enumerate([
    ("Salt Harvest", "Series", 2022, 49), ("Glass Mountain", "Movie", 2023, 116), ("The Quiet Floor", "Movie", 2021, 99),
    ("Orbiting Home", "Movie", 2025, 107), ("Tin Soldiers", "Series", 2020, 42), ("Seven Bridges", "Movie", 2017, 122),
    ("Letters to June", "Movie", 2024, 95), ("Blue Hour", "Movie", 2019, 88), ("Moth and Lamp", "Series", 2024, 36),
    ("A Slow Train North", "Movie", 2022, 113), ("Understudy", "Movie", 2025, 102), ("Low Tide", "Series", 2025, 54),
    ("The Cartographer", "Movie", 2020, 128), ("Winter Garden", "Movie", 2026, 91),
]):
    TITLES[str(401 + i)] = (name, kind, year, minutes, simple(i, name))

# Titles that are in the library, but that nobody has played
UNPLAYED = [
    ("A House of Glass", "Movie", 2017, "Two sisters inherit a greenhouse and the debts that come with it."),
    ("Amber Road", "Series", 2020, "A family of traders follows the old route from the Baltic coast to the south."),
    ("Between Two Tides", "Movie", 2015, "A ferry captain has one day to find out who sank the last boat."),
    ("Clockwork Summer", "Movie", 2022, "A watchmaker's apprentice repairs a town clock that runs backwards."),
    ("Dust and Copper", "Series", 2019, "Three miners dig for a vein that is on no map."),
    ("Eleven Doors", "Movie", 2024, "A locksmith is locked into the house she was hired to open."),
    ("Foxglove", "Series", 2023, "A botanist returns to her village and recognises the poison."),
    ("Ghost Signal", "Movie", 2021, "A radio operator answers a call that was sent forty years ago."),
    ("Half a Kingdom", "Movie", 2016, "Two brothers divide an island and regret it by winter."),
    ("Ink and Iron", "Series", 2018, "A printer and a blacksmith share a workshop and a secret."),
    ("Juniper Street", "Series", 2019, "Six neighbours, one parking space."),
    ("Kite Season", "Movie", 2014, "A father and his daughter try to win the oldest contest in town."),
    ("Low Pressure", "Movie", 2023, "A weather forecaster is right once too often."),
    ("Marble Arch", "Movie", 2012, "A stonemason is asked to carve the same face twice."),
    ("Night Ferry", "Series", 2022, "Every crossing brings one passenger more than it should."),
    ("Orchard Rules", "Movie", 2020, "Four friends run a cider farm without knowing how."),
]
