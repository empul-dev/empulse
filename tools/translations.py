"""Bring the translation files up to date with the texts in the code.

    make translations

Adds new texts without a translation, and drops those that are no longer used. See docs/translating.md.
"""

import sys
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import write_po

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from empulse.i18n import DEFAULT_LANGUAGE, LANGUAGES, LOCALES, read_catalog  # noqa: E402

METHODS = [("**.py", "python"), ("static/js/**.js", "javascript"), ("templates/**.html", "jinja2.ext:babel_extract")]
KEYWORDS = {
    "t": None, "mark": None, "tn": (1, 2),  # Python and JavaScript
    "_": None, "ngettext": (1, 2), "pgettext": ((1, "c"), 2),  # templates
}


def used_texts() -> Catalog:
    found = Catalog()
    options = {"templates/**.html": {"silent": "false"}}
    for path, _, message, _, context in extract_from_dir(ROOT / "empulse", METHODS, options, KEYWORDS):
        # Without the line, which would change in every file with each edit
        found.add(message, locations=[(f"empulse/{path}", None)], context=context)
    return found


def update(name: str) -> int:
    """How many texts have no translation yet."""
    path = LOCALES / f"{name}.po"
    catalog = read_catalog(name) if path.exists() else Catalog(
        locale=name, project="Empulse", version="", header_comment="# Texts of Empulse, see docs/translating.md", fuzzy=False,
    )
    used = used_texts()
    used.creation_date = catalog.creation_date  # or every update would change the file
    catalog.update(used, no_fuzzy_matching=True)
    with open(path, "wb") as file:
        write_po(file, catalog, width=120, include_lineno=False, ignore_obsolete=True, sort_output=True)
    return sum(1 for message in read_catalog(name) if message.id and not all(
        message.string if message.pluralizable else [message.string]
    ))


if __name__ == "__main__":
    for language in LANGUAGES:
        if language != DEFAULT_LANGUAGE:
            print(f"{language}: {update(language)} texts without a translation")
