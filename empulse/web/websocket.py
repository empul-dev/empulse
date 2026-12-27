import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from empulse.database import get_db
from empulse.emby.client import EmbyClient
from empulse.web.auth import SessionUser
from empulse.web.deps import get_session_scope
from empulse.web.servers import may_see_server

logger = logging.getLogger("empulse.ws")
router = APIRouter()


@dataclass(frozen=True)
class Tab:
    user: SessionUser | None
    token_hash: str | None  # of the session it was opened with


class BrowserWSManager:
    MAX_CONNECTIONS = 500
    # Not per address: behind a proxy, everyone has the same one
    MAX_PER_USER = 20

    def __init__(self):
        self.connections: dict[WebSocket, Tab] = {}
        self._opening: list[SessionUser | None] = []  # count too, or several tabs at once would all be the last one

    async def connect(self, ws: WebSocket, user: SessionUser | None, token_hash: str | None = None) -> bool:
        """False if there are too many, then it is closed. With *token_hash*, it ends with that session."""
        user_id = user and user.user_id
        users = *(tab.user for tab in self.connections.values()), *self._opening
        taken = [other and other.user_id for other in users]
        if len(taken) >= self.MAX_CONNECTIONS or taken.count(user_id) >= self.MAX_PER_USER:
            await ws.close(code=1013)  # Try Again Later
            return False
        self._opening.append(user)
        try:
            await ws.accept()
        finally:
            self._opening.remove(user)
        self.connections[ws] = Tab(user, token_hash)
        logger.debug(f"Browser WS connected ({len(self.connections)} total)")
        return True

    def disconnect(self, ws: WebSocket):
        if ws in self.connections:
            del self.connections[ws]
            logger.debug(f"Browser WS disconnected ({len(self.connections)} total)")

    async def _close_ended_sessions(self) -> None:
        if not any(tab.token_hash for tab in self.connections.values()):
            return
        rows = await get_db().execute_fetchall(
            "SELECT token_hash FROM login_sessions WHERE revoked = 0 AND expires_at > ?",
            [datetime.now(timezone.utc).isoformat()])
        valid = {row[0] for row in rows}
        for ws in [ws for ws, tab in self.connections.items() if tab.token_hash and tab.token_hash not in valid]:
            self.disconnect(ws)
            try:
                await ws.close(code=1008)
            except Exception as error:  # the browser is gone already
                logger.debug("Could not close a browser WS: %s", type(error).__name__)

    async def broadcast(self, target: str, server: EmbyClient):
        """Tell the browsers of everyone who may see this server that something changed there."""
        await self._close_ended_sessions()
        msg = json.dumps({"type": "refresh", "target": target})
        for ws, tab in list(self.connections.items()):
            # Without any login, there is nothing to see
            if tab.user and not may_see_server(await get_session_scope(tab.user), server):
                continue
            try:
                await ws.send_text(msg)
            except Exception:
                self.disconnect(ws)


manager = BrowserWSManager()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # Authenticate WebSocket connections when auth is enabled
    from empulse.config import settings
    user = token_h = None
    if settings.auth_password or settings.emby_api_key:
        from empulse.web.auth import verify_session_token, hash_token, COOKIE_NAME

        token = ws.cookies.get(COOKIE_NAME)
        user = verify_session_token(token, settings.secret_key) if token else None
        if user is None:
            await ws.close(code=1008)
            return

        # Check DB for revoked session (same check as AuthMiddleware)
        db = get_db()
        token_h = hash_token(token)
        cursor = await db.execute(
            "SELECT revoked FROM login_sessions WHERE token_hash = ?",
            [token_h],
        )
        row = await cursor.fetchone()
        if not row or row["revoked"]:
            await ws.close(code=1008)
            return

    if not await manager.connect(ws, user, token_h):
        return
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(ws)
