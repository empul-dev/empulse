import asyncio
import html
import logging
import ipaddress
import re
import socket
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import urlparse

import httpx
from empulse.config import settings
from empulse.emby.models import (
    EmbyLibrary, EmbyNowPlayingItem, EmbyRatedItem, EmbySessionInfo, EmbyUser, PlaybackReportingAnswer,
    PlaybackReportingRow,
)
from empulse.emby.server import EmbyServer

logger = logging.getLogger("empulse.emby")

# (primary_item_type, child_item_type, display_label, empty_unit) per Emby collection type.
LIBRARY_ITEM_TYPES = {
    "movies": ("Movie", "Movie", "Movies", "movie"),
    "tvshows": ("Series", "Episode", "TV Shows", "series"),
    "music": ("Audio", "Audio", "Music", "track"),
}
DEFAULT_ITEM_TYPES = "Movie,Series,Audio"

PLAYBACK_REPORTING_PAGE = 5000


class PlaybackReportingError(Exception):
    """The plugin is missing or refused a query. The message is safe to show."""

_LINK_LOCAL_NETS = [
    ipaddress.ip_network("169.254.0.0/16"),  # IPv4 link-local / cloud metadata
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
]


def _resolve_ips(hostname: str) -> list:
    """Resolve hostname to IP addresses; empty list if resolution fails."""
    try:
        results = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    ips = []
    for *_, sockaddr in results:
        try:
            ips.append(ipaddress.ip_address(sockaddr[0]))
        except ValueError:
            pass
    return ips


def validate_emby_url(server: EmbyServer) -> None:
    """Refuse to boot on an unsafe EMBY_URL (S-2 key-in-clear, E-4 metadata SSRF).

    Self-hosted Emby normally lives on loopback or a private LAN over plain HTTP,
    so those stay allowed. Only the genuinely dangerous cases are blocked:
    plaintext HTTP to a *public* host (API key sent unencrypted over the WAN) and
    resolution to the link-local / cloud-metadata range. Both have env overrides.
    If the host can't be resolved yet (e.g. DNS not ready at container start) we
    stay lenient rather than block a legitimate start-up.
    """
    parsed = urlparse(server.url)
    host = parsed.hostname or ""
    if not host:
        raise RuntimeError(f"EMBY_URL '{server.url}' has no hostname")

    ips = _resolve_ips(host)
    is_loopback = host == "localhost" or any(ip.is_loopback for ip in ips)
    is_private = any(ip.is_private for ip in ips)  # RFC1918 + loopback + link-local
    is_public = bool(ips) and not is_loopback and not is_private

    if not settings.emby_allow_private and any(
        ip in net for ip in ips for net in _LINK_LOCAL_NETS
    ):
        raise RuntimeError(
            f"EMBY_URL '{server.url}' resolves to the link-local/metadata "
            "range (169.254.0.0/16) — a common SSRF target, not a real Emby server. "
            "Set EMBY_ALLOW_PRIVATE=1 to override."
        )

    if (
        parsed.scheme == "http"
        and is_public
        and not settings.emby_allow_insecure
    ):
        raise RuntimeError(
            f"EMBY_URL '{server.url}' uses plain http:// to public host "
            f"'{host}' — the Emby API key would be sent unencrypted over the "
            "internet. Use https:// or set EMBY_ALLOW_INSECURE=1 to override."
        )


class Image(NamedTuple):
    content: bytes
    content_type: str


class EmbyImageError(Exception):
    """Emby could not be asked for an image, as opposed to not having one."""


class EmbyClient:
    def __init__(self, server: EmbyServer):
        self.base_url = server.base_url
        self.api_key = server.api_key
        self._client = httpx.AsyncClient(
            timeout=15.0,
            # Without a limit, or everything would wait for the images that a slow Emby does not answer
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
            headers={"X-Emby-Token": self.api_key} if self.api_key else {},
        )
        if self.base_url.startswith("http://") and not any(
            self.base_url.startswith(f"http://{h}")
            for h in ("localhost", "127.0.0.1", "[::1]")
        ):
            logger.warning(
                "Emby URL uses plain HTTP (%s). API key will be sent unencrypted. "
                "Consider using HTTPS.",
                self.base_url,
            )

    async def get_server_info(self) -> dict:
        r = await self._client.get(f"{self.base_url}/System/Info")
        r.raise_for_status()
        return r.json()

    async def get_sessions(self) -> list[EmbySessionInfo]:
        r = await self._client.get(f"{self.base_url}/Sessions")
        r.raise_for_status()
        data = r.json()
        return [EmbySessionInfo(**s) for s in data]

    async def get_users(self) -> list[EmbyUser]:
        r = await self._client.get(f"{self.base_url}/Users")
        r.raise_for_status()
        data = r.json()
        return [EmbyUser(**u) for u in data]

    async def get_libraries(self) -> list[EmbyLibrary]:
        r = await self._client.get(f"{self.base_url}/Library/VirtualFolders")
        r.raise_for_status()
        data = r.json()
        return [EmbyLibrary(**lib) for lib in data]

    async def get_library_item_count(self, library_id: str, item_types: str = "") -> int:
        """Count items in a library. Without item_types the recursive count includes
        seasons/extras/box-sets; pass e.g. "Movie" or "Series" for a real count."""
        params = {"ParentId": library_id, "Recursive": "true", "Limit": 0}
        if item_types:
            params["IncludeItemTypes"] = item_types
        r = await self._client.get(f"{self.base_url}/Items", params=params)
        r.raise_for_status()
        return r.json().get("TotalRecordCount", 0)

    async def get_item(self, item_id: str) -> dict:
        """Fetch full item metadata. Uses /Items?Ids= which works without user context."""
        r = await self._client.get(
            f"{self.base_url}/Items",
            params={
                "Ids": item_id,
                "Fields": "Overview,People,Genres,Studios,CommunityRating,CriticRating,"
                          "OfficialRating,ProductionYear,PremiereDate,ExternalUrls,"
                          "ProviderIds,MediaStreams,RunTimeTicks,Taglines,OriginalTitle,"
                          "SeriesName,SeriesId,ParentIndexNumber,IndexNumber,ParentId,"
                "DateCreated",
            },
        )
        r.raise_for_status()
        items = r.json().get("Items", [])
        if not items:
            return {}
        return items[0]

    async def get_image(
        self, path: str, width: int, *, retries: int = 1, timeout: float = 10
    ) -> Image | None:
        """Fetch an image. None if Emby has no such image.

        Raises EmbyImageError, and nothing else, if every attempt failed."""
        error = ""
        for attempt in range(1 + retries):
            if attempt:
                await asyncio.sleep(1)
            try:
                r = await self._client.get(
                    f"{self.base_url}{path}", params={"maxWidth": str(width)}, timeout=timeout
                )
            except Exception as e:
                error = type(e).__name__
                continue
            if r.status_code == 404:
                return None
            content_type = r.headers.get("content-type", "image/jpeg").partition(";")[0].strip().lower()
            if r.status_code != 200:
                error = f"HTTP {r.status_code}"
            elif not content_type.startswith("image/"):
                # e.g. a proxy answering 200 with its own error page
                error = f"unexpected content type {content_type}"
            else:
                return Image(r.content, content_type)
        raise EmbyImageError(error)

    async def get_recently_added(self, limit: int = 10, item_type: str = "") -> list[dict]:
        params = {
            "SortBy": "DateCreated",
            "SortOrder": "Descending",
            "Recursive": "true",
            "Limit": str(limit),
            "Fields": (
                "DateCreated,ProductionYear,Overview,Genres,CommunityRating,"
                "RunTimeTicks,Taglines,SeriesName,SeriesId,ParentIndexNumber,"
                "IndexNumber,OriginalTitle"
            ),
            "IncludeItemTypes": item_type or "Movie,Episode",
        }
        r = await self._client.get(f"{self.base_url}/Items", params=params)
        r.raise_for_status()
        return r.json().get("Items", [])

    _IDENTITY_FIELDS = "ProviderIds,ProductionYear,RunTimeTicks,SeriesId"

    async def get_all_movies(self, page_size: int = 1000) -> list[dict]:
        """Every movie in every library, with provider IDs."""
        movies: list[dict] = []
        while True:
            r = await self._client.get(
                f"{self.base_url}/Items",
                params={
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie",
                    "SortBy": "SortName",
                    "StartIndex": str(len(movies)),
                    "Limit": str(page_size),
                    "Fields": self._IDENTITY_FIELDS,
                },
            )
            r.raise_for_status()
            page = r.json().get("Items", [])
            movies += page
            if len(page) < page_size:
                return movies

    async def get_movies_by_id(self, item_ids: list[str]) -> list[dict]:
        """Those of the given movies that still exist."""
        return await self.get_items_by_id(item_ids, "Movie")

    async def get_movie_ratings(self, item_ids: list[str]) -> dict[str, float]:
        """Community rating (0 to 10) by item ID, for the movies that have one."""
        items = await self.get_items_by_id(item_ids, "Movie", fields="CommunityRating", timeout=5)
        rated = [EmbyRatedItem.model_validate(i) for i in items]
        return {i.id: i.community_rating for i in rated if i.community_rating}

    async def get_items_by_id(
        self,
        item_ids: list[str],
        item_type: str | None,
        page_size: int = 100,
        fields: str = _IDENTITY_FIELDS,
        timeout: float | None = None,
    ) -> list[dict]:
        """Those of the given items that still exist and are of this type, or of any."""
        ids = [i for i in item_ids if i.isdigit()]  # anything else is not an Emby ID
        items: list[dict] = []
        for start in range(0, len(ids), page_size):
            r = await self._client.get(
                f"{self.base_url}/Items",
                params={"Ids": ",".join(ids[start:start + page_size]), "Fields": fields},
                timeout=timeout or httpx.USE_CLIENT_DEFAULT,
            )
            r.raise_for_status()
            items += [i for i in r.json().get("Items", []) if item_type in (None, i.get("Type"))]
        return items

    async def get_played_items(self, item_ids: list[str]) -> list[EmbyNowPlayingItem]:
        fields = "ProductionYear,RunTimeTicks,SeriesName,SeriesId,ParentIndexNumber,IndexNumber"
        items = await self.get_items_by_id(item_ids, None, fields=fields)
        return [EmbyNowPlayingItem.model_validate(i) for i in items]

    async def get_playback_reporting_rows(self, before: datetime) -> list[PlaybackReportingRow]:
        """What the plugin Playback Reporting recorded before a time, and rows whose time is broken."""
        columns = ", ".join(f.alias for f in PlaybackReportingRow.model_fields.values() if f.alias)
        limit = before.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        # Stored in the local time of the server, which only the server can convert
        started = "datetime(DateCreated, 'utc')"
        rows: list[PlaybackReportingRow] = []
        while True:
            last_id = rows[-1].row_id if rows else 0
            # The plugin takes no parameters. A number and a formatted time cannot break the query.
            page = await self._query_playback_reporting(
                f"SELECT rowid AS row_id, {started} AS started_at, {columns} FROM PlaybackActivity "
                f"WHERE rowid > {last_id} AND ({started} <= '{limit}' OR {started} IS NULL) "
                f"ORDER BY rowid LIMIT {PLAYBACK_REPORTING_PAGE}"
            )
            rows += [PlaybackReportingRow.model_validate(r) for r in page]
            if len(page) < PLAYBACK_REPORTING_PAGE:
                return rows

    async def _query_playback_reporting(self, query: str) -> list[dict]:
        r = await self._client.post(
            f"{self.base_url}/user_usage_stats/submit_custom_query",
            json={"CustomQueryString": query, "ReplaceUserId": False},
            timeout=60,
        )
        if r.status_code == 404:
            raise PlaybackReportingError("Playback Reporting is not installed in Emby.")
        r.raise_for_status()
        answer = PlaybackReportingAnswer.model_validate(r.json())
        # Errors come as HTML with a stack trace. Without any rows it can also say "Query executed".
        if answer.message and not answer.message.startswith("Query executed"):
            logger.error("Playback Reporting: %s", answer.message)
            # The text before the stack trace only names the exception
            reason = re.search(r"<pre>Error: ([^\r\n<]+)", answer.message)
            text = reason[1] if reason else re.sub(r"<[^>]*>", " ", answer.message.partition("<pre>")[0])
            text = " ".join(html.unescape(text).split())
            raise PlaybackReportingError(f"Playback Reporting answered with an error: {text[:200]}")
        return [dict(zip(answer.columns, row, strict=True)) for row in answer.results]

    async def get_random_poster_ids(self, limit: int) -> list[str]:
        """Random Movie/Series IDs that have a primary image (login poster wall)."""
        params = {
            "SortBy": "Random",
            "Recursive": "true",
            "Limit": str(limit),
            "IncludeItemTypes": "Movie,Series",
            "ImageTypes": "Primary",
            "Fields": "PrimaryImageAspectRatio",
        }
        r = await self._client.get(f"{self.base_url}/Items", params=params)
        r.raise_for_status()
        return [item["Id"] for item in r.json().get("Items", []) if item.get("Id")]

    async def get_catalog_page(
        self,
        limit: int = 100,
        start_index: int = 0,
        search: str = "",
        parent_id: str = "",
        include_item_types: str = "Series",
    ) -> dict:
        params = {
            "Recursive": "true",
            "IncludeItemTypes": include_item_types,
            "SortBy": "SortName",
            "SortOrder": "Ascending",
            "StartIndex": str(max(0, start_index)),
            "Limit": str(max(1, limit)),
            "Fields": "ProductionYear,Overview,PremiereDate,DateCreated",
        }
        if search:
            params["SearchTerm"] = search
        if parent_id:
            params["ParentId"] = parent_id
        # A page can hold 1000 items with their descriptions
        r = await self._client.get(f"{self.base_url}/Items", params=params, timeout=60)
        r.raise_for_status()
        data = r.json()
        return {
            "items": data.get("Items", []),
            "total": data.get("TotalRecordCount", 0),
        }

    async def get_series_catalog_page(
        self,
        limit: int = 100,
        start_index: int = 0,
        search: str = "",
        parent_id: str = "",
    ) -> dict:
        return await self.get_catalog_page(
            limit=limit,
            start_index=start_index,
            search=search,
            parent_id=parent_id,
            include_item_types="Series",
        )

    async def authenticate_user(self, username: str, password: str) -> dict | None:
        """Authenticate a user against Emby via AuthenticateByName.

        Returns {"user_id": ..., "username": ..., "is_admin": bool, "server_id": ...} on success,
        None for bad credentials. Raises httpx exceptions on network/timeout errors.
        """
        auth_header = (
            'MediaBrowser Client="Empulse", Device="Server", '
            'DeviceId="empulse-auth", Version="1.0"'
        )
        r = await self._client.post(
            f"{self.base_url}/Users/AuthenticateByName",
            headers={"X-Emby-Authorization": auth_header},
            json={"Username": username, "Pw": password},
        )
        if r.status_code == 401:
            return None
        r.raise_for_status()
        data = r.json()
        user = data["User"]
        return {
            "user_id": user["Id"],
            "username": user["Name"],
            "is_admin": bool(user.get("Policy", {}).get("IsAdministrator", False)),
            "server_id": user.get("ServerId") or data.get("ServerId"),
        }

    async def stop_session(self, session_id: str) -> bool:
        """Send a stop command to an active Emby session. Returns True on success."""
        try:
            r = await self._client.post(
                f"{self.base_url}/Sessions/{session_id}/Playing/Stop",
            )
            r.raise_for_status()
            return True
        except Exception as e:
            logger.error(f"Failed to stop session {session_id}: {e}")
            return False

    def get_user_image_url(self, user_id: str) -> str:
        return f"/api/img/user/{user_id}"

    async def close(self):
        await self._client.aclose()
