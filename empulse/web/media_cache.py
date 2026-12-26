import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from empulse.emby.server import EmbyServer

logger = logging.getLogger("empulse.media_cache")

MAX_CACHE_BYTES = 200 * 1024 * 1024
FRESH_SECONDS = 3600
RASTER_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
_JSON_TYPE = "application/json"

# Only files named like this are counted and evicted: the directory sits beside
# the database, where other programs may keep a cache/ of their own.
_OWN_FILE = re.compile(r"[0-9a-f]{64}-\d+(\.tmp)?")


@dataclass(frozen=True)
class CachedImage:
    content: bytes
    content_type: str
    fresh: bool  # the requested width, fetched recently enough to skip asking Emby


class MediaCache:
    """Emby posters, backdrops and item metadata on disk, for when Emby is down.

    Every failure is a cache miss: a page must never break because of the cache.
    Each file holds its content type, a newline and the content.
    """

    def __init__(self, directory: Path | None, server: EmbyServer, max_bytes: int = MAX_CACHE_BYTES):
        self._directory = directory  # None disables the cache
        self._emby_url = server.base_url
        self._max_bytes = max_bytes
        self._total_bytes: int | None = None  # unknown until the first write scans the directory
        self._write_lock = threading.Lock()
        self._error_logged = False
        # Not the default executor: DNS lookups run there too, and during an outage
        # hanging ones would block the very reads that are meant to bridge it
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-cache")

    @classmethod
    def beside_database(cls, db_path: str, server: EmbyServer) -> "MediaCache":
        directory = None if db_path == ":memory:" else Path(db_path).parent / "cache"
        return cls(directory, server)

    async def get_image(self, kind: str, item_id: str, width: int) -> CachedImage | None:
        """The image at this width, otherwise the largest one stored at another width."""
        return await self._run(self._read_image, self._key(kind, item_id), width)

    async def put_image(self, kind: str, item_id: str, width: int, content: bytes, content_type: str) -> None:
        if content_type in RASTER_TYPES:
            await self._run(self._write, f"{self._key(kind, item_id)}-{width}", content, content_type)

    async def get_item(self, item_id: str) -> dict:
        """Saved Emby metadata, or {} if there is none."""
        return await self._run(self._read_item, f"{self._key('item', item_id)}-0") or {}

    async def put_item(self, item_id: str, item: dict) -> None:
        await self._run(
            self._write, f"{self._key('item', item_id)}-0", json.dumps(item).encode(), _JSON_TYPE
        )

    def _key(self, kind: str, item_id: str) -> str:
        # IDs are only unique within one Emby server, so its URL is part of the key
        return hashlib.sha256("\0".join((kind, self._emby_url, item_id)).encode()).hexdigest()

    async def _run(self, function: Callable, *args):
        if self._directory is None:
            return None
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor, function, *args)
        except (OSError, ValueError) as e:
            if not self._error_logged:
                self._error_logged = True
                logger.warning("Media cache %s is not usable, continuing without it: %s", self._directory, e)
            return None

    def _read(self, path: Path) -> tuple[str, bytes, float] | None:
        try:
            with path.open("rb") as f:
                modified = os.fstat(f.fileno()).st_mtime
                content_type, _, content = f.read().partition(b"\n")
        except FileNotFoundError:
            return None
        return content_type.decode("ascii", "replace"), content, modified

    def _read_image(self, key: str, width: int) -> CachedImage | None:
        entry = self._read(self._directory / f"{key}-{width}")
        exact = entry is not None
        if not exact:
            others = [p for p in self._directory.glob(f"{key}-*") if p.suffix != ".tmp"]
            if not others:
                return None
            entry = self._read(max(others, key=lambda p: int(p.name.rpartition("-")[2])))
        if entry is None or entry[0] not in RASTER_TYPES:
            return None
        content_type, content, modified = entry
        # A negative age means the clock was set back
        fresh = exact and 0 <= time.time() - modified < FRESH_SECONDS
        return CachedImage(content, content_type, fresh)

    def _read_item(self, name: str) -> dict | None:
        entry = self._read(self._directory / name)
        return json.loads(entry[1]) if entry else None

    def _write(self, name: str, content: bytes, content_type: str) -> None:
        data = content_type.encode() + b"\n" + content
        path = self._directory / name
        with self._write_lock:
            self._directory.mkdir(parents=True, exist_ok=True)
            if self._total_bytes is None:
                self._total_bytes = sum(size for _, size, _ in self._own_files())
            try:
                replaced = path.stat().st_size
            except FileNotFoundError:
                replaced = 0
            temporary = path.with_name(f"{name}.tmp")
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            self._total_bytes += len(data) - replaced
            if self._total_bytes > self._max_bytes:
                self._evict()

    def _own_files(self) -> list[tuple[float, int, Path]]:
        files = []
        for path in self._directory.iterdir():
            if _OWN_FILE.fullmatch(path.name):
                stat = path.stat()
                files.append((stat.st_mtime, stat.st_size, path))
        return files

    def _evict(self) -> None:
        """Delete the oldest files. Frees 10 % extra so not every write has to scan."""
        files = sorted(self._own_files())
        self._total_bytes = sum(size for _, size, _ in files)
        for _, size, path in files:
            if self._total_bytes <= self._max_bytes * 0.9:
                break
            path.unlink(missing_ok=True)
            self._total_bytes -= size
