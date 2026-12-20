"""Per-client fixed-window rate limit for every public route group (HTTP and the WebSocket handshake).

ponytail: in-process counters. One uvicorn worker is the deployment; with N workers each allows the limit, so move
the counters to Redis (INCR + EXPIRE) if that changes. The client is the socket peer: forwarded headers are
ignored on purpose (config.py), so behind a proxy or tunnel the limit is shared by everyone behind it.
"""

import logging
import time

log = logging.getLogger(__name__)
WINDOW_SECONDS = 60
LIMITS = {
    "/twilio/": 300,
    "/api/": 120,
    "/ws/": 60,
    "/sandbox/": 10,
    "/demo": 30,
}  # requests per window per client address
MAX_KEYS = 10_000  # memory bound: unseen clients past this are refused until the window rolls over

_window = 0
_counts: dict[tuple[str, str], int] = {}


def allowed(client: str, group: str, limit: int) -> bool:
    global _window
    now = int(time.monotonic() // WINDOW_SECONDS)
    if now != _window:
        _window = now
        _counts.clear()
    key = (client, group)
    if key not in _counts and len(_counts) >= MAX_KEYS:
        return False
    _counts[key] = _counts.get(key, 0) + 1
    return _counts[key] <= limit


def reset() -> None:
    _counts.clear()


class RateLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            group = next((p for p in LIMITS if scope["path"].startswith(p)), None)
            client = (scope.get("client") or ("unknown", 0))[0]
            if group and not allowed(client, group, LIMITS[group]):
                log.warning("event=rate_limited group=%s", group.strip("/"))
                if scope["type"] == "http":
                    headers = [(b"retry-after", str(WINDOW_SECONDS).encode()), (b"content-type", b"text/plain")]
                    await send({"type": "http.response.start", "status": 429, "headers": headers})
                    await send({"type": "http.response.body", "body": b"Too many requests"})
                else:
                    await send({"type": "websocket.close", "code": 1008})  # before accept: handshake refused
                return
        await self.app(scope, receive, send)
