import asyncio
import html
import logging
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timezone
from functools import partial
from typing import NamedTuple, TypeVar
from urllib.parse import urlparse

import httpx
from empulse.config import settings
from empulse.emby.models import (
    EmbyFoundItems, EmbyLibrary, EmbyLogin, EmbyNowPlayingItem, EmbyPublicInfo, EmbyRatedItem, EmbySessionInfo, EmbyUser,
    EmbyStoredItem, EmbyUsedItem, PlaybackReportingAnswer, PlaybackReportingRow,
)
from empulse.emby.server import EmbyServer, KnownServer, ServerUsers, UnknownServerError
from empulse.i18n import mark

logger = logging.getLogger("empulse.emby")

# (primary_item_type, child_item_type, display_label, empty_unit) per Emby collection type.
LIBRARY_ITEM_TYPES = {
    "movies": ("Movie", "Movie", mark("Movies"), "movie"),
    "tvshows": ("Series", "Episode", mark("TV Shows"), "series"),
    "music": ("Audio", "Audio", mark("Music"), "track"),
}
DEFAULT_ITEM_TYPES = "Movie,Series,Audio"

PLAYBACK_REPORTING_PAGE = 5000
ITEMS_PAGE = 1000
Item = TypeVar("Item", EmbyStoredItem, EmbyUsedItem)
NOT_ASKED = mark("Emby has not answered yet.")


class PlaybackReportingError(Exception):
    """The plugin is missing or refused a query. The message is safe to show."""


class IncompleteAnswerError(Exception):
    """Emby announced more than it sent, or sends the same again."""


def require_new_items(seen: set[str], ids: Iterable[str]) -> None:
    """Raises IncompleteAnswerError if a page has nothing new, because then the listing would never end."""
    before = len(seen)
    seen.update(ids)
    if len(seen) == before:
        raise IncompleteAnswerError("Emby repeats a page")


def describe_problem(error: Exception) -> str:
    """Why a request failed. Safe to show to admins. In English, so translate it with t()."""
    if isinstance(error, UnknownServerError):
        return error.args[0] if error.args else ""  # str() would lose what t() needs
    if isinstance(error, IncompleteAnswerError):
        return mark("Emby sent an incomplete answer.")
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 401:
            return mark("Emby did not accept the API key.")
        return mark("Emby answered with status %(status)s.", status=status)
    if isinstance(error, httpx.TimeoutException):
        return mark("Emby did not answer in time.")
    if isinstance(error, httpx.HTTPError):
        return mark("Emby could not be reached.")
    return mark("Emby sent an unexpected answer.")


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


# Not SVG, which can contain scripts. Opened on its own, it would run them with the rights of the viewer
RASTER_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif", "image/avif", "image/bmp"}


class Image(NamedTuple):
    content: bytes
    content_type: str


class EmbyImageError(Exception):
    """Emby could not be asked for an image, as opposed to not having one."""


# Given the ID of a server and a way to ask for its users, see db/servers.py
Recognise = Callable[[str, Callable[[], Awaitable[ServerUsers]]], Awaitable[KnownServer]]

_ITEM_IDS = ("Id", "SeriesId", "SeasonId", "ParentId")


def _with_prefixes(known: KnownServer, item: dict) -> dict:
    if not known.id_prefix:
        return item
    return item | {key: known.add_prefix(str(item[key])) for key in _ITEM_IDS if item.get(key)}


class EmbyClient:
    """The only place that knows the IDs of Emby itself. Those it takes and returns carry their server."""

    def __init__(self, server: EmbyServer, recognise: Recognise | None = None):
        """Without *recognise*, the IDs stay as they are."""
        self.pinned = False  # once recognised, no other server is accepted at this address
        # Whether a configured server that is down could be the original of this one
        self.may_be_copy: Callable[[], bool] = lambda: False
        self.problem: str | None = NOT_ASKED  # why it does not work right now, None if it does
        self.server_name = ""
        self.server_id = ""
        self._recognise = recognise
        self._known = None if recognise else KnownServer(None, "")
        self._may_have_changed = False
        self.base_url = server.base_url
        self.api_key = server.api_key
        self._link_url = server.link_url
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

    def owns(self, owner_id: str) -> bool:
        return self._known is not None and self._known.strip_prefix(owner_id) is not None

    async def public_info(self, timeout: float | None = None) -> EmbyPublicInfo:
        r = await self._client.get(f"{self.base_url}/System/Info/Public", timeout=timeout or httpx.USE_CLIENT_DEFAULT)
        r.raise_for_status()
        try:
            return EmbyPublicInfo.model_validate(r.json())
        except ValueError as error:
            raise UnknownServerError(mark("Emby did not send the ID of its server")) from error

    async def recognise(
        self, user_id: str = "", timeout: float | None = None, *, info: EmbyPublicInfo | None = None
    ) -> KnownServer:
        """Ask Emby which server it is. *user_id* is a user it is known to have, without a prefix."""
        if self._recognise is None:
            return self._known

        async def load_users() -> ServerUsers:
            r = await self._client.get(f"{self.base_url}/Users", timeout=timeout or httpx.USE_CLIENT_DEFAULT)
            if user_id and r.status_code in (401, 403):  # a missing or wrong API key must not block the login
                return ServerUsers([user_id], is_complete=False)
            r.raise_for_status()
            return ServerUsers([EmbyUser.model_validate(u).id for u in r.json()], is_complete=True)

        info = info or await self.public_info(timeout)
        if self.pinned and self.server_id and self.server_id != info.server_id:
            raise UnknownServerError(mark("The Emby server at this address changed. Restart Empulse."))
        self._known = await self._recognise(info.server_id, load_users)
        self.server_id = info.server_id
        self.server_name = info.server_name or info.server_id
        self._may_have_changed = False
        return self._known

    def forget_server(self) -> None:
        """Do not use any ID until the server is recognised again."""
        self._known = None

    def note_problem(self, error: Exception | None) -> None:
        """Remember how the last request went. Safe to show to admins."""
        self.problem = None if error is None else describe_problem(error)

    def check_server_again(self) -> None:
        """Before the next ID is used, because after an outage another server can be at this address."""
        self._may_have_changed = True

    async def _known_server(self, timeout: float | None = None) -> KnownServer:
        if self._known and not (self._may_have_changed and self._recognise):
            return self._known
        return await self.recognise(timeout=timeout)

    async def get_server_info(self) -> dict:
        r = await self._client.get(f"{self.base_url}/System/Info")
        r.raise_for_status()
        return r.json()

    async def get_sessions(self) -> list[EmbySessionInfo]:
        known = await self._known_server()
        r = await self._client.get(f"{self.base_url}/Sessions")
        r.raise_for_status()
        data = r.json()
        sessions = [EmbySessionInfo(**s) for s in data]
        for session in sessions:
            session.server_number = known.number
            session.user_id = known.add_prefix(session.user_id)
            if item := session.now_playing_item:
                item.id = known.add_prefix(item.id)
                item.series_id = known.add_prefix(item.series_id)
        return sessions

    async def get_users(self) -> list[EmbyUser]:
        # Asked each time, because the server ID of the users gets stored and has to be a known one
        known = await self.recognise()
        r = await self._client.get(f"{self.base_url}/Users")
        r.raise_for_status()
        data = r.json()
        users = [EmbyUser(**u) for u in data]
        for user in users:
            user.id = known.add_prefix(user.id)
            if self.pinned:
                user.server_id = self.server_id
        return users

    async def get_libraries(self) -> list[EmbyLibrary]:
        known = await self._known_server()
        r = await self._client.get(f"{self.base_url}/Library/VirtualFolders")
        r.raise_for_status()
        data = r.json()
        libraries = [EmbyLibrary(**lib) for lib in data]
        for library in libraries:
            library.id = known.add_prefix(library.id)
            library.server_number = known.number
        return libraries

    async def get_library_item_count(self, library_id: str, item_types: str = "") -> int:
        """Count items in a library. Without item_types the recursive count includes
        seasons/extras/box-sets; pass e.g. "Movie" or "Series" for a real count."""
        parent_id = (await self._known_server()).strip_prefix(library_id)
        if parent_id is None:
            return 0
        params = {"ParentId": parent_id, "Recursive": "true", "Limit": 0}
        if item_types:
            params["IncludeItemTypes"] = item_types
        r = await self._client.get(f"{self.base_url}/Items", params=params)
        r.raise_for_status()
        return r.json().get("TotalRecordCount", 0)

    async def _get_every(
        self, path: str, model: type[Item], item_types: str, *,
        is_last: Callable[[list[Item]], bool] = lambda page: False, **params: str,
    ) -> list[Item]:
        """All items, with their prefixes. Raises IncompleteAnswerError rather than leaving some out.

        *is_last* tells from a page that those after it are not needed."""
        known = await self._known_server()
        found: dict[str, Item] = {}
        seen: set[str] = set()
        start = total = 0
        while True:
            r = await self._client.get(
                f"{self.base_url}{path}",
                params={
                    "Recursive": "true", "IncludeItemTypes": item_types, "SortBy": "SortName",
                    "StartIndex": str(start), "Limit": str(ITEMS_PAGE), **params,
                },
                timeout=httpx.Timeout(60, connect=5),
            )
            r.raise_for_status()
            answer = r.json()
            # Only the fields that are needed: with its streams, an episode takes several KB
            page = [model.model_validate(item) for item in answer["Items"]]
            found.update((item.id, item) for item in page)
            start += len(page)
            total = max(total, answer.get("TotalRecordCount") or 0)
            if page and is_last(page):
                total = 0
                break
            if not page or start >= total > 0:
                break
            require_new_items(seen, (item.id for item in page))
        # Also if something was added or deleted in between, which moves the pages
        if len(found) < total:
            raise IncompleteAnswerError(f"{len(found)} of {total} items")
        for item in found.values():
            item.id = known.add_prefix(item.id)
            item.series_id = known.add_prefix(item.series_id)
        return list(found.values())

    async def get_stored_items(self, item_type: str) -> list[EmbyStoredItem]:
        """Every item of this type, with its files."""
        fields = "ProductionYear,DateCreated,Path,Size"
        if item_type == "Movie":  # for the versions. Emby takes twice as long with them
            fields += ",MediaSources"
        return await self._get_every("/Items", EmbyStoredItem, item_type, Fields=fields)

    async def get_used_items(self, user_id: str) -> list[EmbyUsedItem]:
        """The movies and episodes this user played, or started without finishing them."""
        emby_id = (await self._known_server()).strip_prefix(user_id)
        # Newer versions of Emby leave out the date unless asked for it
        get = partial(
            self._get_every, f"/Users/{emby_id}/Items", EmbyUsedItem, "Movie,Episode",
            Fields="ProductionYear,SeriesId,SeriesName,UserDataLastPlayedDate",
        )

        def has_all_dates(page: list[EmbyUsedItem]) -> bool:
            dated = [item.user_data.last_played is not None for item in page]
            return not dated[-1] and dated == sorted(dated, reverse=True)

        # What was stopped after a moment has nothing but a date, and what was marked as played may have none
        by_date = await get(SortBy="DatePlayed", SortOrder="Descending", is_last=has_all_dates)
        return [
            *(item for item in by_date if item.user_data.last_played),
            *await get(Filters="IsPlayed"), *await get(Filters="IsResumable"),
        ]

    async def get_items_marked_as_played(self, user_id: str) -> list[EmbyUsedItem]:
        """The movies and episodes that Emby has marked as played for this user."""
        emby_id = (await self._known_server()).strip_prefix(user_id)
        if emby_id is None:
            return []
        return await self._get_every(
            f"/Users/{emby_id}/Items", EmbyUsedItem, "Movie,Episode",
            Filters="IsPlayed", Fields="ProductionYear,SeriesId,SeriesName",
        )

    def web_link(self, item_id: str) -> str:
        """The page of an item in Emby, for a browser."""
        emby_id = self._known.strip_prefix(item_id) if self._known else None
        return f"{self._link_url}/web/index.html#!/item?id={emby_id}&serverId={self.server_id}"

    async def get_item(self, item_id: str) -> dict:
        """Fetch full item metadata. Uses /Items?Ids= which works without user context."""
        known = await self._known_server()
        emby_id = known.strip_prefix(item_id)
        if emby_id is None:
            return {}
        r = await self._client.get(
            f"{self.base_url}/Items",
            params={
                "Ids": emby_id,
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
        return _with_prefixes(known, items[0])

    async def get_item_image(
        self, item_id: str, kind: str, width: int, *, retries: int = 1, timeout: float = 10
    ) -> Image | None:
        """The image of this kind, such as Primary. None if Emby has none that is safe to show.

        Raises EmbyImageError, and nothing else, if every attempt failed."""
        return await self._get_image("Items", item_id, kind, width, retries, timeout)

    async def get_user_image(self, user_id: str, width: int) -> Image | None:
        """The same for the picture of a user."""
        return await self._get_image("Users", user_id, "Primary", width, retries=1, timeout=10)

    async def _is_missing(self, emby_id: str) -> bool:
        """Whether Emby says that it does not have this item. Without a clear answer, it may have it."""
        try:
            r = await self._client.get(f"{self.base_url}/Items", params={"Ids": emby_id, "Limit": "1"}, timeout=3)
            return r.status_code == 200 and EmbyFoundItems.model_validate(r.json()).items == []
        except (httpx.HTTPError, ValueError):
            return False

    async def _get_image(
        self, owner: str, owner_id: str, kind: str, width: int, retries: int, timeout: float
    ) -> Image | None:
        error = ""
        for attempt in range(1 + retries):
            if attempt:
                await asyncio.sleep(1)
            try:
                emby_id = (await self._known_server(timeout)).strip_prefix(owner_id)
                if emby_id is None:
                    return None
                r = await self._client.get(
                    f"{self.base_url}/{owner}/{emby_id}/Images/{kind}",
                    params={"maxWidth": str(width)}, timeout=timeout,
                )
                # Emby answers like this if it does not have the item, but also if something went wrong.
                # Asking saves a further attempt, so without one there is no reason to
                if r.status_code == 500 and owner == "Items" and attempt < retries and await self._is_missing(emby_id):
                    return None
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
            elif content_type not in RASTER_TYPES:
                return None
            else:
                return Image(r.content, content_type)
        raise EmbyImageError(error)

    async def get_recently_added(self, limit: int = 10, item_type: str = "") -> list[dict]:
        known = await self._known_server()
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
        return [_with_prefixes(known, i) for i in r.json().get("Items", [])]

    _IDENTITY_FIELDS = "ProviderIds,ProductionYear,RunTimeTicks,SeriesId"

    async def get_all_movies(self, page_size: int = 1000) -> list[dict]:
        """Every movie in every library, with provider IDs."""
        known = await self._known_server()
        movies: list[dict] = []
        seen: set[str] = set()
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
            movies += [_with_prefixes(known, i) for i in page]
            if len(page) < page_size:
                return movies
            require_new_items(seen, (str(item.get("Id")) for item in page))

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
        if not item_ids:
            return []
        known = await self._known_server(timeout)
        stripped = [known.strip_prefix(i) for i in item_ids]
        ids = [i for i in stripped if i and i.isdigit()]  # anything else is not an Emby ID
        items: list[dict] = []
        for start in range(0, len(ids), page_size):
            r = await self._client.get(
                f"{self.base_url}/Items",
                params={"Ids": ",".join(ids[start:start + page_size]), "Fields": fields},
                timeout=timeout or httpx.USE_CLIENT_DEFAULT,
            )
            r.raise_for_status()
            items += [
                _with_prefixes(known, i) for i in r.json().get("Items", []) if item_type in (None, i.get("Type"))
            ]
        return items

    async def find_series(self, name: str) -> list[str]:
        """The IDs of the series with exactly this name."""
        known = await self._known_server()
        r = await self._client.get(
            f"{self.base_url}/Items",
            params={"Recursive": "true", "IncludeItemTypes": "Series", "SearchTerm": name, "Limit": "50"},
            timeout=5,  # a page waits for it
        )
        r.raise_for_status()
        return [known.add_prefix(str(i["Id"])) for i in r.json().get("Items", []) if i.get("Name") == name]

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
        known = await self._known_server()
        rows: list[PlaybackReportingRow] = []
        seen: set[str] = set()
        while True:
            last_id = rows[-1].row_id if rows else 0
            # The plugin takes no parameters. A number and a formatted time cannot break the query.
            page = await self._query_playback_reporting(
                f"SELECT rowid AS row_id, {started} AS started_at, {columns} FROM PlaybackActivity "
                f"WHERE rowid > {last_id} AND ({started} <= '{limit}' OR {started} IS NULL) "
                f"ORDER BY rowid LIMIT {PLAYBACK_REPORTING_PAGE}"
            )
            for values in page:
                row = PlaybackReportingRow.model_validate(values)
                row.server_number = known.number
                row.user_id = known.add_prefix(row.user_id)
                row.item_id = known.add_prefix(row.item_id)
                rows.append(row)
            if len(page) < PLAYBACK_REPORTING_PAGE:
                return rows
            require_new_items(seen, (str(row.row_id) for row in rows[-len(page):]))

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
        known = await self._known_server()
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
        return [known.add_prefix(item["Id"]) for item in r.json().get("Items", []) if item.get("Id")]

    async def get_catalog_page(
        self,
        limit: int = 100,
        start_index: int = 0,
        search: str = "",
        parent_id: str = "",
        include_item_types: str = "Series",
    ) -> dict:
        known = await self._known_server()
        emby_parent_id = known.strip_prefix(parent_id) if parent_id else ""
        if emby_parent_id is None:
            return {"items": [], "total": 0}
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
        if emby_parent_id:
            params["ParentId"] = emby_parent_id
        # A page can hold 1000 items with their descriptions
        r = await self._client.get(f"{self.base_url}/Items", params=params, timeout=60)
        r.raise_for_status()
        data = r.json()
        return {
            "items": [_with_prefixes(known, i) for i in data.get("Items", [])],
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

    async def _refuse_other_server(self) -> None:
        """Before a password is sent. Only with several servers, where someone chose this one."""
        if self.pinned and self.server_id and (await self.public_info()).server_id != self.server_id:
            raise UnknownServerError(mark("The Emby server at this address changed. Restart Empulse."))

    async def authenticate_user(self, username: str, password: str) -> dict | None:
        """Authenticate a user against Emby via AuthenticateByName.

        Returns {"user_id": ..., "username": ..., "is_admin": bool, "server_id": ...} on success,
        None for bad credentials. Raises httpx exceptions on network/timeout errors, and ValueError if
        the answer is not from Emby, such as the error page of a proxy.
        """
        await self._refuse_other_server()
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
        login = EmbyLogin.model_validate(r.json())
        user = login.user
        if not user.id:
            raise ValueError("Emby did not send the ID of the user")
        # Asked each time, because the user is stored under the ID with the prefix
        known = await self.recognise(user.id)
        return {
            "user_id": known.add_prefix(user.id),
            "username": user.name,
            "is_admin": user.policy is not None and user.policy.is_administrator,
            "server_id": self.server_id if self.pinned else user.server_id or login.server_id,
        }

    async def stop_session(self, session_id: str) -> bool:
        """Send a stop command to an active Emby session. Returns True on success."""
        try:
            # A failed poll leaves the last stream visible even if the address changes hands.
            if self.server_id and (await self.public_info()).server_id != self.server_id:
                raise UnknownServerError("Emby server changed before playback could be stopped")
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
