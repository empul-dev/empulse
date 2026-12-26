"""Shared loop of the background syncs that match the history to Emby's library."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger("empulse.identity_sync")

SYNC_INTERVAL = 3600
RETRY_INTERVAL = 300


async def run_hourly(name: str, sync: Callable[[], Awaitable[object]], is_complete: Callable[[], bool]) -> None:
    """*is_complete* tells whether every server answered the last sync. Otherwise it is repeated soon."""
    while True:
        try:
            await sync()
            delay = SYNC_INTERVAL if is_complete() else RETRY_INTERVAL
        except Exception as e:
            logger.warning("%s identity sync failed, nothing changed: %s", name, type(e).__name__)
            delay = RETRY_INTERVAL
        await asyncio.sleep(delay)
