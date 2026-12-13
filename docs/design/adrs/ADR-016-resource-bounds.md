---
id: "ADR-016"
title: "Resource bounds: Redis lifecycle, state TTL, bounded retries and input"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-004"]
evidence: "implemented"
---

# ADR-016: Resource bounds: Redis lifecycle, state TTL, bounded retries and input

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

## Implementation
Implemented in PLAN-005 (Develop run 5): `main.lifespan` creates the shared client (`state_machine.connect()`, `shared_redis`), `CallStateMachine(..., owns_client=)` and `aclose()`; `_update` sets `ex=CALL_STATE_TTL_SECONDS` (86400, integer > 600, invalid fails at import) and retries at most 10 times with jitter before `StateContention(RedisError)` (a `RedisError` rather than the originally sketched `RuntimeError`, so the relay fails closed with no new code and `/twilio/sms` does not confuse it with missing config); dashboard maps it to 503 + `Retry-After: 1`; SMS returns empty TwiML; hangup under contention still ends the call (204); `/twilio/status` returns 500; relay close 1011 with `suppress(RedisError)` on teardown; caps 1000 chars (redact, then truncate) / 20 turns / 40 messages. Read-only `snapshot()` not adopted. Accepted gaps: head-truncation can push a cue past 1000 chars in one utterance (no authority granted); frame size relies on uvicorn's default 16 MiB `--ws-max-size`; no TTL sweep for pre-deploy keys. Tests: `tests/test_resource_bounds.py`, `tests/test_state_machine.py`.

## Context
NFR-004 gaps: `CallStateMachine.from_env()` creates a Redis client per WebSocket and per request; state keys have no TTL; `_update` retries without bound; `caller_turns`, history and prompts grow without limit; `snapshot()` is a write transaction polled every 0.25 s.

## Decision
We will:
- Create one Redis client in a FastAPI lifespan inside the running loop (not at module level; tests call `asyncio.run` repeatedly). Keep the zero-arg `from_env` seam and add an ownership flag so shared clients are not closed per request. No ping at startup. Do not set `socket_timeout` below about 16 s (SSE `xread` blocks 15 s); consider a separate SSE client.
- Refresh the state TTL with `ex=` on every SET in `_update` (default 24 h, env `CALL_STATE_TTL_SECONDS`, must exceed the 600 s Rose maximum).
- Bound `WatchError` retries (10, jittered), then raise a distinct error: 503 on HTTP, fail-closed in the relay.
- Cap `caller_turns` (prune old keys; evidence outside the window is kept, so risk only ratchets up; `verify` needs the latest turn as the max key). Trim history from the front, keeping a user turn first and never the in-flight playback entry. Cap prompts at 1000 chars, truncated before storing.
- Making `snapshot()` read-only to cut write contention stays OPTIONAL ("consider"); it is not part of the decision unless the human adds it.

## Alternatives considered
- Module-level client: breaks tests and loop ownership; rejected.
- Unbounded retries (today): hangs under contention; rejected.
- No TTL: leaks keys forever; rejected.

## Consequences
- Positive: bounded memory and Redis keys; fewer connections; clear 503 under contention.
- Negative: pruning changes verification windows; a read-only `snapshot()` changes the "expired approval -> risk_state" normalization path; shares the `_update` change set with ADR-012(A) and ADR-014; schema fields need defaults.
