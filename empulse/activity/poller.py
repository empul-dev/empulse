import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from empulse.config import settings
from empulse.emby.client import EmbyClient, LIBRARY_ITEM_TYPES
from empulse.emby.server import DuplicateServerError
from empulse.activity.processor import ActivityProcessor
from empulse.web.websocket import BrowserWSManager

logger = logging.getLogger("empulse.poller")


METADATA_SYNC_INTERVAL = 3600  # Re-sync libraries/users every hour
METADATA_RETRY_INTERVAL = 300


class SessionPoller:
    def __init__(
        self, client: EmbyClient, processor: ActivityProcessor, ws_manager: BrowserWSManager, *, first: bool = True,
        after_user_sync: Callable[[], Awaitable[None]] | None = None,
    ):
        self._after_user_sync = after_user_sync
        self.first = first
        self.client = client
        self.processor = processor
        self.ws_manager = ws_manager
        self._poll_event = asyncio.Event()
        self._next_metadata_sync = 0.0
        self._is_metadata_synced = False

    async def trigger_poll(self):
        """Trigger an immediate poll (called from WebSocket listener)."""
        self._poll_event.set()

    async def run(self):
        """Main polling loop."""
        logger.info(f"Poller starting (interval: {settings.poll_interval}s)")
        await self._sync_metadata()
        was_working = False

        while True:
            is_working = False
            try:
                await self._poll()
                is_working = True
                await self.ws_manager.broadcast("now-playing", self.client)
            except Exception as e:
                logger.error(f"Poll error: {e}")

            if is_working:
                missed = not was_working and not self._is_metadata_synced  # it was down when it was due
                if missed or time.monotonic() >= self._next_metadata_sync:
                    await self._sync_metadata()
            was_working = is_working

            # Wait for either the interval or an immediate trigger
            try:
                await asyncio.wait_for(
                    self._poll_event.wait(),
                    timeout=settings.poll_interval,
                )
                self._poll_event.clear()
            except asyncio.TimeoutError:
                pass

    async def _poll(self):
        try:
            sessions = await self.client.get_sessions()
        except Exception as error:
            self.client.note_problem(error)
            self.client.check_server_again()
            if isinstance(error, DuplicateServerError):  # another poller has its streams now
                await self.processor.process_sessions([])
            else:
                await self.processor.save_missing()
            raise
        self.client.note_problem(None)
        await self.processor.process_sessions(sessions)

    async def _sync_metadata(self):
        """Sync server details, users and libraries from Emby."""
        self._is_metadata_synced = False
        self._next_metadata_sync = time.monotonic() + METADATA_RETRY_INTERVAL
        try:
            from empulse.connections import sync_details
            from empulse.database import get_db
            from empulse.db import users as users_db, libraries as libraries_db, servers as servers_db

            db = get_db()

            # Sync users
            emby_users = await self.client.get_users()
            is_pinned = self.client.pinned is True
            await users_db.mark_and_log_out_removed_users(
                db, emby_users, pinned_server=self.client.server_id if is_pinned else None,
                may_be_copy=is_pinned and self.client.may_be_copy(),
            )
            for u in emby_users:
                # Admins of any other server are normal users here
                is_admin = self.first and u.policy is not None and u.policy.is_administrator
                await users_db.upsert_user(db, {
                    "emby_user_id": u.id,
                    "username": u.name,
                    "is_admin": 1 if is_admin else 0,
                    "thumb_url": self.client.get_user_image_url(u.id) if u.primary_image_tag else None,
                    "last_seen": None,
                    "server_id": u.server_id,
                    "is_first_server": self.first,
                })

            # Their signed cookie still says admin. Without a policy, Emby did not say what they are.
            no_admins = [u.id for u in emby_users if u.policy is not None and not (self.first and u.policy.is_administrator)]
            await users_db.revoke_sessions(db, no_admins, role="admin")
            await db.commit()

            if self._after_user_sync:
                await self._after_user_sync()

            # After the users, which show which server it is
            await sync_details(db, self.client, is_first=self.first)

            # Plays can be older than their user here, or the server of the user was guessed wrongly
            await servers_db.assign_plays(db)
            await db.commit()

            # Sync libraries
            libs = await self.client.get_libraries()
            for lib in libs:
                mapping = LIBRARY_ITEM_TYPES.get(lib.collection_type or "")
                primary_type = mapping[0] if mapping else ""
                child_type = mapping[1] if mapping else ""
                count = await self.client.get_library_item_count(lib.id, primary_type)
                child_count = (
                    await self.client.get_library_item_count(lib.id, child_type)
                    if child_type and child_type != primary_type
                    else None
                )
                await libraries_db.upsert_library(db, {
                    "emby_library_id": lib.id,
                    "name": lib.name,
                    "library_type": lib.collection_type or "unknown",
                    "item_count": count,
                    "child_count": child_count,
                    "server_id": lib.server_number,
                })
            # Without any, the server is more likely still starting
            if libs and not (is_pinned and self.client.may_be_copy()):
                await libraries_db.delete_missing_libraries(db, libs[0].server_number, [lib.id for lib in libs])

            self._is_metadata_synced = True
            self._next_metadata_sync = time.monotonic() + METADATA_SYNC_INTERVAL
            logger.info(f"Metadata synced: {len(emby_users)} users, {len(libs)} libraries")
        except Exception as e:
            logger.error(f"Metadata sync failed: {e}")
