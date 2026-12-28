"""When a movie or episode is finished, see GLOSSARY.md."""

from collections.abc import Hashable

# How far a play has to get to count as watched
WATCHED_PERCENT = 80


class Finished:
    """Told all plays of a person in the order of their start, it says which of them finished the title."""

    def __init__(self):
        self._pending: dict[Hashable, int] = {}  # seconds played since the title was last finished

    def add(self, title: Hashable, seconds: int, watched: bool, runtime: float) -> bool:
        """*watched* is that of the play. *runtime* is in seconds, 0 if it is unknown."""
        self._pending[title] = self._pending.get(title, 0) + seconds
        # Watching only the last minutes on the next evening does not finish it again
        if not watched or self._pending[title] < runtime / 2:
            return False
        self._pending[title] = 0
        return True
