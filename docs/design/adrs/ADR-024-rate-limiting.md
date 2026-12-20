# ADR-024: Rate limiting on public endpoints

Status: Accepted (2026-12-19). Closes the gap noted in ADR-022 (build prompt invariant: every public endpoint is rate-limited).

## Decision
- `backend/app/rate_limit.py`: pure ASGI middleware, so it covers HTTP and the WebSocket handshake. Fixed 60 s window per (socket peer address, route group): `/twilio/` 300, `/api/` 120, `/ws/` 60. `/healthz` and `/readyz` are exempt so probes never flap.
- Over the limit: HTTP 429 with `Retry-After: 60`; WebSocket closed with 1008 before accept. Logged as `event=rate_limited group=...` (no address).
- Counted before signature or bearer checks, so unauthenticated floods are bounded too.
- Memory bound: at most 10,000 keys per window; unseen clients past that are refused until the window rolls over.

## Trade-offs
- In-process counters, no new dependency and no Redis round trip on every request. With more than one uvicorn worker each worker allows the full limit; move to Redis `INCR`/`EXPIRE` if the deployment changes.
- The key is the socket peer. Forwarded headers stay ignored (config.py), so behind one proxy or tunnel the limit is shared by all clients. Limits are sized for that: a call makes a handful of Twilio webhooks and one relay socket; the dashboard SSE reconnects at most every 2 s.

## STRIDE
- Denial of service: bounds request rate per peer and table size; legitimate traffic is far below the limits.
- Spoofing: a spoofed `X-Forwarded-For` cannot dodge the limit (not read).
- Information disclosure: no addresses or paths with SIDs are logged.
- Tampering / repudiation / elevation: not applicable; the limiter only refuses.

## Amendment (2026-12-19, independent review)
- Behind a reverse proxy the socket peer is the proxy, so each limit became one global bucket. Unsigned floods could then lock real Twilio webhooks out. The fix: uvicorn now rewrites the client from `X-Forwarded-For` when `FORWARDED_ALLOW_IPS` trusts the proxy. compose.yaml sets `*`, which is safe only with the loopback-published port. The proxy must overwrite incoming `X-Forwarded-For`; Caddy does by default. This supersedes the "not read" line above, but only for deployments that set `FORWARDED_ALLOW_IPS`.
- A full key table (`MAX_KEYS`) now fails open instead of refusing new clients. A rotating attacker gets a fresh bucket per address anyway, and refusing would lock out Twilio.
