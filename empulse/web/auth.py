import asyncio
import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from empulse.db.display import CHOICES
from empulse.db.users import name_key
from empulse.web.display import apply_choice

COOKIE_NAME = "empulse_session"
SESSION_MAX_AGE = 7 * 24 * 3600  # 7 days
LOCAL_ADMIN = "__admin__"  # signed in with AUTH_PASSWORD, so without a user of Emby


@dataclass
class SessionUser:
    user_id: str      # Emby UUID or LOCAL_ADMIN
    username: str      # Display name (loaded from DB)
    role: str          # "admin" or "viewer"


def _encode_user_id(user_id: str) -> str:
    return base64.urlsafe_b64encode(user_id.encode()).decode().rstrip("=")


def _decode_user_id(encoded: str) -> str:
    # Re-add padding
    padded = encoded + "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(padded).decode()


def create_session_token(secret: str, user_id: str, role: str) -> str:
    """Create an HMAC-signed token: {timestamp}.{nonce}.{user_id_b64}.{role}.{hmac_sig}"""
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    uid_b64 = _encode_user_id(user_id)
    payload = f"{ts}.{nonce}.{uid_b64}.{role}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def hash_token(token: str) -> str:
    """SHA-256 hash of a token for DB storage."""
    return hashlib.sha256(token.encode()).hexdigest()


def verify_session_token(token: str, secret: str) -> SessionUser | None:
    """Verify an HMAC-signed 5-part token. Returns SessionUser or None."""
    try:
        parts = token.split(".")
        if len(parts) != 5:
            return None
        ts, nonce, uid_b64, role, sig = parts
        if role not in ("admin", "viewer"):
            return None
        payload = f"{ts}.{nonce}.{uid_b64}.{role}"
        expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        age = time.time() - int(ts)
        if not (0 <= age <= SESSION_MAX_AGE):
            return None
        user_id = _decode_user_id(uid_b64)
        return SessionUser(user_id=user_id, username="", role=role)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


LoginTarget = tuple[int | None, str]  # the position of the server in the config, None without any, and the name_key


class LoginRateLimiter:
    """In-memory rate limiter for login attempts (IP + account-level).

    Account-level protection is a real lockout, not just a rate limit: after
    `max_account_attempts` failures within `account_window_seconds` for a
    given username on a server — regardless of source IP — the account is locked for an
    escalating duration (`LOCK_DURATIONS`, indexed by repeat-offense count).
    A password that another server accepted is a failure as well, see `record_accepted_elsewhere`.
    """

    MAX_TRACKED_KEYS = 10_000
    LOCK_DURATIONS = (15 * 60, 60 * 60, 24 * 60 * 60)  # 15m -> 1h -> 24h

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        max_account_attempts: int = 5,
        account_window_seconds: int = 600,
    ):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self.max_account_attempts = max_account_attempts
        self.account_window = account_window_seconds
        self._attempts: dict[str | LoginTarget, list[float]] = defaultdict(list)
        self._account_lockouts: dict[LoginTarget, float] = {}
        self._account_strikes: dict[LoginTarget, int] = defaultdict(int)
        self._salt = secrets.token_bytes(32)  # new with each start
        self._accepted_elsewhere: set[tuple[int, bytes]] = set()

    def _key_limited(self, key: str | LoginTarget, max_att: int, window: int) -> bool:
        now = time.time()
        self._attempts[key] = [t for t in self._attempts[key] if now - t < window]
        return len(self._attempts[key]) >= max_att

    def is_limited(self, ip: str, username: str = "", server: int | None = None) -> bool:
        now = time.time()
        if len(self._attempts) > self.MAX_TRACKED_KEYS:
            self._cleanup(now)
        if self._key_limited(f"ip:{ip}", self.max_attempts, self.window):
            return True
        if username:
            locked_until = self._account_lockouts.get((server, name_key(username)))
            if locked_until and now < locked_until:
                return True
        return False

    def record(self, ip: str, username: str = "", servers: Iterable[int | None] = (None,)):
        """One failed attempt. *servers* also has those without this name: a lock must not tell where it exists."""
        self._attempts[f"ip:{ip}"].append(time.time())
        self._record_account(username, servers)

    async def record_accepted_elsewhere(self, username: str, password: str, servers: Iterable[int]):
        """One attempt on the servers that did not accept a password another one did.

        Otherwise someone could guess the password of an equal name by changing their own. The same
        password counts once, so that signing in often locks nobody."""
        servers = list(servers)
        if not servers:
            return
        # Slow on purpose, so that nobody can find out the password from it. In a thread, or all requests would wait
        tried = await asyncio.to_thread(
            hashlib.scrypt, f"{name_key(username)}\n{password}".encode(), salt=self._salt, n=2**14, r=8, p=1)
        new = [server for server in servers if (server, tried) not in self._accepted_elsewhere]
        if len(self._accepted_elsewhere) > self.MAX_TRACKED_KEYS:
            self._accepted_elsewhere.clear()
        self._accepted_elsewhere.update((server, tried) for server in new)
        self._record_account(username, new)

    def _record_account(self, username: str, servers: Iterable[int | None]):
        now = time.time()
        for server in servers if username else ():
            account = server, name_key(username)
            self._attempts[account].append(now)
            if self._key_limited(account, self.max_account_attempts, self.account_window):
                strike = self._account_strikes[account]
                duration = self.LOCK_DURATIONS[min(strike, len(self.LOCK_DURATIONS) - 1)]
                self._account_lockouts[account] = now + duration
                self._account_strikes[account] = strike + 1
                self._attempts[account] = []

    def reset(self, ip: str, username: str = "", server: int | None = None):
        self._attempts.pop(f"ip:{ip}", None)
        self.reset_account(username, [server])

    def reset_account(self, username: str, servers: Iterable[int | None]):
        for server in servers if username else ():
            account = server, name_key(username)
            self._attempts.pop(account, None)
            self._account_lockouts.pop(account, None)
            self._account_strikes.pop(account, None)

    def _cleanup(self, now: float):
        max_window = max(self.window, self.account_window)
        expired = [k for k, ts in self._attempts.items()
                   if not ts or now - ts[-1] > max_window]
        for k in expired:
            del self._attempts[k]
        expired_locks = [u for u, until in self._account_lockouts.items() if now > until]
        for u in expired_locks:
            self._account_lockouts.pop(u, None)
            self._account_strikes.pop(u, None)


login_limiter = LoginRateLimiter()


def check_origin(request: Request) -> bool:
    """Verify the request Origin/Referer matches the server host (CSRF protection).

    Denies requests without Origin or Referer on state-changing methods,
    since browsers always send Origin on cross-origin form POSTs.
    """
    expected_host = request.headers.get("host", "")

    origin = request.headers.get("origin")
    if origin:
        return urlparse(origin).netloc == expected_host

    referer = request.headers.get("referer")
    if referer:
        return urlparse(referer).netloc == expected_host

    # No Origin or Referer — deny for state-changing methods (browsers
    # always send Origin on cross-origin POST/PUT/DELETE).
    return False


# Routes that require admin role
ADMIN_PREFIXES = (
    "/settings",
    "/api/backup",
    "/api/restore",
    "/api/servers",
    "/api/linked-users",
    "/api/update-check",
    "/api/play-time",
    "/reviews",
    "/cleanup",
    "/api/cleanup",
    "/transcoding",
    "/api/transcode-causes",
    "/api/charts/top-users",
)
ADMIN_PAGES = ("/users",)  # only this path: below it are the pages of each user
ADMIN_METHODS_ROUTES = [
    # (method, prefix) — routes that require admin for specific methods
    ("DELETE", "/api/history/"),
    ("PUT", "/api/users/"),
    ("DELETE", "/api/users/"),
]


class AuthMiddleware:
    """Multi-user auth middleware with Emby-based RBAC and CSRF origin checking."""

    EXCLUDED_PREFIXES = ("/login", "/logout", "/static", "/ws", "/api/random-posters", "/api/login-posters/")

    def __init__(self, app, secret: str = ""):
        self.app = app
        self.secret = secret

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        refusal = await self._check(Request(scope))
        await (refusal or self.app)(scope, receive, send)

    async def _check(self, request: Request) -> Response | None:
        """The response that refuses the request, or None to let it through."""
        path = request.url.path
        if any(path.startswith(p) for p in self.EXCLUDED_PREFIXES):
            return None

        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return self._redirect_login(request)

        session_user = verify_session_token(token, self.secret)
        if not session_user:
            return self._redirect_login(request)

        # Check DB for revoked session
        from empulse.database import get_db
        db = get_db()
        token_h = hash_token(token)
        # Every request asks this. Fetched at once, because each call waits for the thread of the database
        rows = await db.execute_fetchall(
            f"""SELECT s.username, s.revoked, {', '.join(f'u.{name}' for name in CHOICES)}
                FROM login_sessions s LEFT JOIN users u ON u.emby_user_id = s.emby_user_id WHERE s.token_hash = ?""",
            [token_h],
        )
        row = next(iter(rows), None)
        if not row or row["revoked"]:
            return self._redirect_login(request)

        # Fill in username from DB
        session_user.username = row["username"] or session_user.user_id
        apply_choice(request, None if session_user.user_id == LOCAL_ADMIN else dict(row))

        # CSRF origin check for state-changing methods
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            if not check_origin(request):
                return Response(status_code=403)

        # RBAC: admin-only routes
        if session_user.role != "admin":
            if path in ADMIN_PAGES or any(path.startswith(p) for p in ADMIN_PREFIXES):
                return self._forbidden(request)
            for method, prefix in ADMIN_METHODS_ROUTES:
                if request.method == method and path.startswith(prefix):
                    return self._forbidden(request)

        # Rate limit authenticated API usage per user (unauth'd /api paths are
        # already excluded above via EXCLUDED_PREFIXES).
        if path.startswith("/api/"):
            from empulse.web.rate_limit import api_limiter, image_limiter

            limiter = image_limiter if path.startswith("/api/img/") else api_limiter
            if limiter.is_limited(session_user.user_id):
                return Response(status_code=429, headers={"Retry-After": "60"})
            limiter.record(session_user.user_id)

        request.state.user = session_user
        return None

    def _redirect_login(self, request: Request) -> Response:
        if request.headers.get("hx-request"):
            return Response(status_code=401)
        return RedirectResponse("/login", status_code=302)

    def _forbidden(self, request: Request) -> Response:
        if request.headers.get("hx-request"):
            return Response(status_code=403)
        from empulse.app import templates
        return templates.TemplateResponse(
            request, "403.html", status_code=403,
        )
