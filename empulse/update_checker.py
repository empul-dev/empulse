from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from empulse.i18n import mark

logger = logging.getLogger("empulse.update_checker")

GITHUB_RELEASES_URL = "https://api.github.com/repos/empul-dev/empulse/releases/latest"


@dataclass
class UpdateInfo:
    update_available: bool = False
    latest_version: str = ""
    current_version: str = ""
    release_url: str = ""
    release_notes: str = ""
    last_checked_at: str = ""
    last_error: str = ""
    checking: bool = False


def describe_problem(error: Exception) -> str:
    """In English, so translate it with t()."""
    if isinstance(error, httpx.HTTPStatusError):
        return mark("GitHub answered with status %(status)s.", status=error.response.status_code)
    if isinstance(error, httpx.TimeoutException):
        return mark("GitHub did not answer in time.")
    if isinstance(error, httpx.HTTPError):
        return mark("GitHub could not be reached.")
    return mark("GitHub sent an unexpected answer.")


def _parse_version(v: str) -> tuple[int, ...] | None:
    """Parse a version string like '0.1.0' or 'v0.1.0' into a tuple of ints."""
    v = v.strip().lstrip("v")
    try:
        return tuple(int(p) for p in v.split("."))
    except (ValueError, AttributeError):
        return None


def _is_newer(latest: str, current: str) -> bool:
    """Return True if latest is strictly newer than current."""
    lat = _parse_version(latest)
    # A test version (0.2.25rc3 or 0.2.25-rc.3) comes right before its release and is never offered itself.
    release = re.sub(r"-?rc\.?\d+$", "", current.strip())
    cur = _parse_version(release)
    if lat is None or cur is None:
        return False
    return lat > cur or (lat == cur and release != current.strip())


class UpdateChecker:
    def __init__(self, current_version: str, interval: int = 86400) -> None:
        self.current_version = current_version
        self.interval = interval
        self.info: UpdateInfo = UpdateInfo(current_version=current_version)
        self._lock = asyncio.Lock()

    async def check_once(self) -> UpdateInfo:
        """Perform a single check against the GitHub releases API."""
        async with self._lock:
            checked_at = datetime.now(timezone.utc).isoformat()
            self.info.checking = True
            self.info.last_error = ""
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    resp = await client.get(
                        GITHUB_RELEASES_URL,
                        headers={"Accept": "application/vnd.github+json"},
                    )
                    resp.raise_for_status()
                    data = resp.json()

                tag = data.get("tag_name", "")
                url = data.get("html_url", "")
                notes = data.get("body", "")

                info = UpdateInfo(
                    update_available=_is_newer(tag, self.current_version),
                    latest_version=tag.lstrip("v"),
                    current_version=self.current_version,
                    release_url=url,
                    release_notes=notes,
                    last_checked_at=checked_at,
                    checking=False,
                )
                self.info = info
                return info
            except Exception as exc:
                self.info.last_checked_at = checked_at
                self.info.last_error = describe_problem(exc)
                self.info.checking = False
                raise

    async def run(self) -> None:
        """Background loop: check on startup, then every `interval` seconds."""
        while True:
            try:
                await self.check_once()
                if self.info.update_available:
                    logger.info(
                        "Update available: v%s (current: v%s)",
                        self.info.latest_version,
                        self.current_version,
                    )
                else:
                    logger.debug("No update available (latest: v%s)", self.info.latest_version)
            except Exception:
                logger.warning("Update check failed: %s", self.info.last_error, exc_info=True)
            await asyncio.sleep(self.interval)
