"""Ask several servers at once, of which some can be down."""

import asyncio
import logging
from collections.abc import Awaitable, Iterable
from typing import TypeVar

logger = logging.getLogger("empulse.emby.answers")

T = TypeVar("T")


async def gather_answers(requests: Iterable[Awaitable[T]]) -> list[T]:
    """Those that arrive. Raises the first error if none does."""
    answers = await asyncio.gather(*requests, return_exceptions=True)
    found = [answer for answer in answers if not isinstance(answer, BaseException)]
    for error in answers:
        if isinstance(error, BaseException):
            if not found or not isinstance(error, Exception):
                raise error
            logger.warning("One Emby server is left out: %s", type(error).__name__)
    return found
