"""Compare titles from different sources."""

import unicodedata


def canonical_name(value: str | None) -> str:
    """Letters and digits of any script, or everything if there are none, as in "!!!"."""
    name = unicodedata.normalize("NFKC", (value or "").casefold())
    if not any(c.isalnum() for c in name):
        return name
    # In some scripts, vowels are marks
    return "".join(c for c in name if c.isalnum() or unicodedata.category(c)[0] == "M")
