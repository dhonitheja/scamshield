---
id: "DI-003"
title: "Redis client (redis-py asyncio) and Redis server"
type: "dependency-interface"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
package: "redis"
version_constraint: ">=5,<8"
satisfies_fr: ["FR-006", "FR-007", "FR-008", "FR-009", "FR-012"]
satisfies_nfr: ["NFR-001", "NFR-002", "NFR-004", "NFR-008"]
constrained_by_adrs: ["ADR-002", "ADR-006", "ADR-007", "ADR-009", "ADR-016"]
---

# DI-003: Redis

## Purpose
Sole persistence: call state, approval digests, SMS and hangup codes, and the dashboard event stream. Installed client: redis 7.4.1. Tests use fakeredis (dev only).

## Classes, Methods and Commands Used
| Item | Where | Notes |
|---|---|---|
| `redis.asyncio.Redis.from_url(REDIS_URL)` | `state_machine.py:61` | Default `redis://localhost:6379/0`; currently one client per request or socket |
| `pipeline(transaction=True)`, `WATCH`, `MGET`, `multi()`, `SET`, `DEL`, `execute()` | `state_machine.py:71-86` | Optimistic transaction over the state and approval keys (ADR-002) |
| `redis.exceptions.WatchError` | `:12`, `:87` | Retry (to be bounded, ADR-016) |
| `SET key digest EX ttl` | `:195` | Approval digest, TTL 1-300 s |
| `SET key sid NX EX ttl` | `twilio_webhooks.py:70` | SMS code uniqueness |
| `GET` / `GETDEL` | `:116` | APPROVE reads, HANGUP consumes. **GETDEL needs Redis server >= 6.2**; redis-py needs no special version for it (added in client 4.0) |
| `SET hangup_key "1" EX ttl`, `DEL` (count as the test) | `dashboard_api.py:105`, `:120` | Single-use hangup credential |
| `XADD stream {event: json} MAXLEN 2000` | `dashboard_api.py:42` | Approximate trimming; no TTL |
| `XREAD {stream: cursor} COUNT 64 BLOCK 15000` | `:47` | SSE source; a client `socket_timeout` below about 16 s breaks it |
| `Redis.aclose()` | `ws_relay.py:268`, `dashboard_api.py:26` | Close; must become ownership-aware (ADR-016) |
| `PING` (planned) | `/readyz` | 1 s timeout (ADR-017) |

## Keys
- `scamshield:{sha256(sid)}:state`: JSON `CallSnapshot`, no TTL today. Planned `EX` refreshed on every write (default 24 h, `CALL_STATE_TTL_SECONDS`, must exceed 600).
- `scamshield:{sha256(sid)}:approval`: SHA-256 digest of the token, TTL 1-300 s (default 120). The shared `{hash}` tag keeps both keys in one cluster slot.
- `scamshield:sms:<sha256(code)>`: SID, TTL equal to the approval TTL.
- `scamshield:hangup:<sha256(sid\0token)>`: "1", TTL.
- `scamshield:dashboard:events`: stream, approximate `maxlen=2000`.

## Data Exchanged
Redacted payloads only in the stream. Raw credentials are never stored (digests only). Raw transcripts are never stored. No Redis auth or TLS is configured in code; use credentials and `rediss://` in `REDIS_URL` when not on loopback.

## Operational notes
- `snapshot()` is currently a write transaction, so the 0.25 s relay poll generates about 4 writes/s per call that contend on WATCH (planned read-only, ADR-016).
- `CallSnapshot(**json)` rejects unknown fields: new fields need defaults and a rolling deploy needs old code to tolerate them.

## Why This Dependency
Needs: atomic multi-key transitions, key TTL, a replayable bounded stream with blocking read, and cross-worker sharing. To replace: a store with compare-and-set (or serializable transactions), per-key TTL and an append-only log with resume IDs (for example Postgres plus LISTEN/NOTIFY). CS-004 `_update` and CS-007 `stream_events` would be rewritten; the transition functions are already pure.
