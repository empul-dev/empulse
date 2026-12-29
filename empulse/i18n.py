"""The language of a request: its texts and numbers. See docs/translating.md."""

import gettext as gettext_module
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from io import BytesIO
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.numbers import get_decimal_symbol, get_group_symbol

LOCALES = Path(__file__).parent / "locales"
DEFAULT_LANGUAGE = "en"  # that of the texts in the code
LANGUAGES = {"en": "English", "de": "Deutsch"}  # each name in its own language

_language: ContextVar[str] = ContextVar("language", default=DEFAULT_LANGUAGE)


def language() -> str:
    return _language.get()


def set_language(chosen: str) -> None:
    """For the current request. Tasks and threads that it starts have the same."""
    _language.set(chosen)


@contextmanager
def untranslated() -> Iterator[None]:
    """For what is remembered for everyone, whatever language they have."""
    token = _language.set(DEFAULT_LANGUAGE)
    try:
        yield
    finally:
        _language.reset(token)


def read_catalog(name: str) -> Catalog:
    with open(LOCALES / f"{name}.po", "rb") as file:
        return read_po(file, locale=name)


@cache
def _translations(name: str) -> gettext_module.NullTranslations:
    if name == DEFAULT_LANGUAGE:
        return gettext_module.NullTranslations()
    compiled = BytesIO()
    write_mo(compiled, read_catalog(name))
    compiled.seek(0)
    return gettext_module.GNUTranslations(compiled)


class Message(str):
    """An English text with its values, which t() can still translate. A value can be a message too."""

    def __new__(cls, text: str, **values):
        message = super().__new__(cls, text % values)
        message.text, message.values = text, values
        return message


def mark(text: str, **values) -> str:
    """Lets the tool find a text that is translated later, such as a constant: ``t(LABELS[key])``.

    With *values*, for a message that is kept, such as the last problem of a server: English until ``t(message)``."""
    return Message(text, **values) if values else text


def message_of(error: Exception) -> str:
    """What the error says, for t(). str() would lose the values of a marked text."""
    return error.args[0] if error.args else ""


def t(text: str, **values) -> str:
    """The text in the language of the request, with *values* for ``%(name)s``."""
    if isinstance(text, Message):
        text, values = text.text, {name: t(value) if isinstance(value, Message) else value for name, value in text.values.items()}
    translated = _translations(language()).gettext(text) if text else ""  # "" would give the head of the file
    return translated % values if values else translated


def tn(one: str, many: str, count: int, **values) -> str:
    return _translations(language()).ngettext(one, many, count) % {"num": count, **values}


# The next two are for the templates: Jinja fills in the values
def pgettext(context: str, text: str) -> str:
    return _translations(language()).pgettext(context, text)


def ngettext(one: str, many: str, count: int) -> str:
    return _translations(language()).ngettext(one, many, count)


@cache
def _script_texts(name: str) -> dict:
    if name == DEFAULT_LANGUAGE:
        return {"plural": "n != 1", "texts": {}}
    catalog = read_catalog(name)
    return {
        "plural": catalog.plural_expr,
        "texts": {
            message.id[0] if message.pluralizable else message.id: message.string
            for message in catalog
            if message.id and any(path.endswith(".js") for path, _ in message.locations)
        },
    }


def script_texts() -> dict:
    """What t() and tn() in app.js look up: the texts of the static scripts, and which plural form a number has."""
    return _script_texts(language())


def number(value: float, digits: int = 0) -> str:
    """``1,234.5``, or ``1.234,5`` in German."""
    symbols = {ord(","): get_group_symbol(language()), ord("."): get_decimal_symbol(language())}
    return f"{value:,.{digits}f}".translate(symbols)


def exact_number(value: float) -> str:
    """With the digits it has, and without groups: ``23.976``, or ``23,976`` in German."""
    return str(value).replace(".", get_decimal_symbol(language()))
