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
| `redis.asyncio.Redis.from_url(REDIS_URL)` | `state_machine.py` `connect` | Default `redis://localhost:6379/0`; one client per process, created by `main.lifespan` via `state_machine.connect()` (PLAN-005); no `socket_timeout`, no `max_connections` |
| `pipeline(transaction=True)`, `WATCH`, `MGET`, `multi()`, `SET`, `DEL`, `execute()` | `state_machine.py` `_update` | Optimistic transaction over the state and approval keys (ADR-002) |
| `redis.exceptions.WatchError` | `state_machine.py` `_update` | Retry, bounded at `MAX_WATCH_RETRIES = 10` with jitter, then `StateContention(RedisError)` (PLAN-005, ADR-016) |
| `SET key digest EX ttl` | `:195` | Approval digest, TTL 1-300 s |
| `SET key sid NX EX ttl` | `twilio_webhooks.py:70` | SMS code uniqueness |
| `GET` / `GETDEL` | `:116` | APPROVE reads, HANGUP consumes. **GETDEL needs Redis server >= 6.2**; redis-py needs no special version for it (added in client 4.0) |
| `SET hangup_key "1" EX ttl`, `DEL` (count as the test) | `dashboard_api.py:105`, `:120` | Single-use hangup credential |
| `XADD stream {event: json} MAXLEN 2000` | `dashboard_api.py:42` | Approximate trimming; no TTL |
| `XREAD {stream: cursor} COUNT 64 BLOCK 15000` | `:47` | SSE source; shares the pool; one pooled connection per open SSE stream; `socket_timeout` stays unset so the 15 s block is safe |
| `Redis.aclose()` | `ws_relay.py` `relay`, `dashboard_api.py:26` | Ownership-aware (`CallStateMachine.aclose()` closes only if `owns_client`; the lifespan closes the shared client once). VERIFIED in redis 7.4.1: `from_url` sets `auto_close_connection_pool=True`, so `Redis.aclose()` calls `pool.disconnect(inuse_connections=True)` and kills connections in use by other tasks; closing the shared client per request would break concurrent relays and SSE streams |
| `PING` (planned) | `/readyz` | 1 s timeout (ADR-017) |

## Keys
- `scamshield:{sha256(sid)}:state`: JSON `CallSnapshot`, `EX` set and refreshed on every write by `_update` (default 86400 s, `CALL_STATE_TTL_SECONDS`, integer > 600; PLAN-005). No sweep: keys written before the deploy get a TTL on their next write.
- `scamshield:{sha256(sid)}:approval`: SHA-256 digest of the token, TTL 1-300 s (default 120). The shared `{hash}` tag keeps both keys in one cluster slot.
- `scamshield:sms:<sha256(code)>`: SID, TTL equal to the approval TTL.
- `scamshield:hangup:<sha256(sid\0token)>`: "1", TTL.
- `scamshield:dashboard:events`: stream, approximate `maxlen=2000`.

## Data Exchanged
Redacted payloads only in the stream. Raw credentials are never stored (digests only). Raw transcripts are never stored. No Redis auth or TLS is configured in code; use credentials and `rediss://` in `REDIS_URL` when not on loopback.

## Operational notes
- `snapshot()` is currently a write transaction, so the 0.25 s relay poll generates about 4 writes/s per call that contend on WATCH and refresh the TTL (read-only `snapshot()` was not adopted in PLAN-005). Contention is bounded by `MAX_WATCH_RETRIES`.
- `CallSnapshot(**json)` rejects unknown fields: new fields need defaults and a rolling deploy needs old code to tolerate them.

## Why This Dependency
Needs: atomic multi-key transitions, key TTL, a replayable bounded stream with blocking read, and cross-worker sharing. To replace: a store with compare-and-set (or serializable transactions), per-key TTL and an append-only log with resume IDs (for example Postgres plus LISTEN/NOTIFY). CS-004 `_update` and CS-007 `stream_events` would be rewritten; the transition functions are already pure.
