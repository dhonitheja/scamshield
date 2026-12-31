"""Per-client fixed-window rate limit for every public route group (HTTP and the WebSocket handshake).

In-process connection limits apply per replica. Cognito also checks a shared per-account Redis bucket.

The key is `scope["client"]`. Behind a reverse proxy that address is the proxy, which would make each limit one
global bucket: an attacker could spend it and lock real Twilio webhooks out. So deployments behind a proxy must
let uvicorn rewrite the client from X-Forwarded-For (`FORWARDED_ALLOW_IPS`, set in compose.yaml; see
docs/DEPLOY.md). That only affects the limiter key: signatures and TwiML still use PUBLIC_BASE_URL (config.py).
"""

import logging
import time

from starlette.responses import Response

log = logging.getLogger(__name__)
WINDOW_SECONDS = 60
LIMITS = {
    "/internal/operations": 120,
    "/api/session/login": 10,
    "/api/session/mfa": 10,
    "/twilio/": 300,
    "/api/": 120,
    "/ws/": 60,
    "/sandbox/": 10,
    "/demo": 30,
}  # requests per window per client address
MAX_KEYS = 10_000  # memory bound: unseen clients past this pass uncounted until the window rolls over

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
        if group.startswith("/api/session/"):
            return False
        # Fail open: refusing would let address rotation lock out Twilio. A new address gets a fresh bucket anyway,
        # so passing it uncounted grants a rotating attacker nothing extra.
        return True
    _counts[key] = _counts.get(key, 0) + 1
    return _counts[key] <= limit


def reset() -> None:
    _counts.clear()


class RateLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            names = [name.lower() for name, _ in scope.get("headers", ())]
            if any(
                names.count(key) > 1
                for key in (
                    b"authorization",
                    b"x-scamshield-identity",
                    b"x-twilio-signature",
                    b"origin",
                    b"content-length",
                )
            ):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await Response(status_code=400, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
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
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH"):
            limit = 65536 if scope["path"].startswith("/twilio/") else 16384
            size = dict(scope["headers"]).get(b"content-length", b"0")
            if not size.isdigit() or len(size) > 10 or int(size) > limit:
                await Response(status_code=413, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
            # Bound chunked bodies too, before FastAPI parses JSON or form fields.
            data = bytearray()
            while True:
                frame = await receive()
                if frame["type"] == "http.disconnect":
                    return
                chunk = frame.get("body", b"")
                if len(data) + len(chunk) > limit:
                    await Response(status_code=413, headers={"Cache-Control": "no-store"})(scope, receive, send)
                    return
                data.extend(chunk)
                if not frame.get("more_body"):
                    break
            consumed = False

            async def replay():
                nonlocal consumed
                if consumed:
                    return await receive()
                consumed = True
                return {"type": "http.request", "body": bytes(data), "more_body": False}

            await self.app(scope, replay, send)
            return
        await self.app(scope, receive, send)
