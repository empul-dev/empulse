"""Answers from Emby that are kept in memory for a short time."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any
from weakref import WeakKeyDictionary

CATALOG_SECONDS = 300
CATALOG_PAGE_SIZE = 1000
RECENT_SECONDS = 60
MAX_ANSWERS = 16  # a catalog can take several MB

_answers: WeakKeyDictionary[Any, OrderedDict[tuple, asyncio.Future]] = WeakKeyDictionary()


async def remember_for(
    owner: Any, key: tuple, seconds: float, load: Callable[[], Awaitable[Any]], limit: int = MAX_ANSWERS
) -> Any:
    """The answer of *load*, for *seconds* after it arrived. It is shared: do not change it.

    Requests at the same time wait for one answer. A failure is raised, but not kept.
    *owner* is what the answers belong to: they go when it does.
    """
    answers = _answers.setdefault(owner, OrderedDict())
    answer = answers.get(key)
    if answer is None:
        answer = answers[key] = asyncio.ensure_future(load())

        def forget() -> None:
            if answers.get(key) is answer:
                del answers[key]

        def loaded(_: asyncio.Future) -> None:
            if answer.cancelled() or answer.exception():
                forget()
            else:
                answer.get_loop().call_later(seconds, forget)

        answer.add_done_callback(loaded)
        if len(answers) > limit:
            answers.popitem(last=False)
    else:
        answers.move_to_end(key)
    # Shielded, because others may wait for it when this request is cancelled
    return await asyncio.shield(answer)


async def get_catalog(client: Any, search: str, parent_id: str, include_item_types: str) -> list[dict]:
    """The whole catalog, so that paging and sorting do not load it again."""

    async def load() -> list[dict]:
        items: list[dict] = []
        while True:
            page = await client.get_catalog_page(
                limit=CATALOG_PAGE_SIZE,
                start_index=len(items),
                search=search,
                parent_id=parent_id,
                include_item_types=include_item_types,
            )
            found = page.get("items", [])
            items += found
            total = int(page.get("total", 0) or 0)
            complete = len(items) >= total if total else len(found) < CATALOG_PAGE_SIZE
            if complete or not found:
                return items

    return await remember_for(client, ("catalog", search, parent_id, include_item_types), CATALOG_SECONDS, load)


async def get_recently_added(client: Any, limit: int, item_type: str) -> list[dict]:
    return await remember_for(
        client, ("recent", limit, item_type), RECENT_SECONDS,
        lambda: client.get_recently_added(limit=limit, item_type=item_type),
    )
