"""Query results that stay valid until the database changes."""

import copy
import functools
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any
from weakref import WeakKeyDictionary

import aiosqlite

from empulse.i18n import untranslated

MAX_RESULTS = 512  # a dashboard and the graphs take about 30, for each user
_results: WeakKeyDictionary[aiosqlite.Connection, OrderedDict[tuple, tuple]] = WeakKeyDictionary()


async def _version(db: aiosqlite.Connection) -> tuple:
    """Changes with every write, and every quarter of an hour, since that is when a local day can begin."""
    # total_changes() counts the writes of this connection, data_version those of all others.
    # A rollback does not lower the count, so writes must not be rolled back on this connection.
    # Do not use db.total_changes instead: it waits for the connection in the event loop, while
    # the connection may be waiting for the event loop to run local_date. That is a deadlock.
    # Read to the end at once: an open statement keeps the connection on an old state, which hides the writes of others.
    [version] = await db.execute_fetchall("SELECT total_changes(), data_version FROM pragma_data_version")
    return *version, int(time.time() // 900)


async def remember(db: aiosqlite.Connection, key: tuple, compute: Callable[[], Awaitable[Any]]) -> Any:
    """The result of *compute*, or the last one if the database is the same. It is shared: do not change it."""
    results = _results.setdefault(db, OrderedDict())
    version = await _version(db)  # before computing, so a write in the meantime outdates the result
    found = results.get(key)
    if found is None or found[0] != version:
        found = results[key] = (version, await compute())
    results.move_to_end(key)
    if len(results) > MAX_RESULTS:
        results.popitem(last=False)
    return found[1]


def cached(query: Callable) -> Callable:
    """Remember the results of a query, for each combination of arguments.

    Not for queries that depend on the time of day, such as the last 24 hours. Texts in them stay
    English, because the result is for every language: translate them after the query.
    """

    @functools.wraps(query)
    async def wrapper(db: aiosqlite.Connection, *args, **kwargs):
        key = (query.__module__, query.__name__, args, tuple(sorted(kwargs.items())))
        with untranslated():
            result = await remember(db, key, lambda: query(db, *args, **kwargs))
        return copy.deepcopy(result)

    return wrapper
