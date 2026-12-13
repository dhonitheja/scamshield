---
id: "CS-007"
title: "dashboard_api and events: authenticated controls and redacted SSE stream"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/dashboard_api.py"]
satisfies_fr: ["FR-010", "FR-011", "FR-012", "FR-014"]
satisfies_nfr: ["NFR-001", "NFR-002", "NFR-004"]
constrained_by_adrs: ["ADR-006", "ADR-008", "ADR-009", "ADR-011", "ADR-013", "ADR-014", "ADR-016"]
---

# CS-007: dashboard_api (plus planned events.py)

## Description
Router `prefix="/api"` with `dependencies=[Depends(require_dashboard)]` (`dashboard_api.py:17`). Publishes redacted call events to Redis stream `scamshield:dashboard:events` and serves them over SSE, and exposes single-use control actions.

## Public Interface
- `STREAM = "scamshield:dashboard:events"` (`:18`).
- `async get_machine()` (`:21`): FastAPI generator dependency; `from_env()` then `machine.aclose()` in `finally` (a no-op on the lifespan-owned shared client).
- `async publish_call(machine, sid, snapshot, *, transcript=None, evidence=None)` (`:29-42`): payload `{callSid, state, turn_id, current_risk, peak_risk, rose_active}` plus redacted `transcript` and evidence quotes; `xadd(..., maxlen=2000)`.
- `async stream_events(redis, cursor)` (`:45`): `xread(count=64, block=15000)`; yields `: heartbeat` on empty read, else `id/event: call/data` frames.
- `GET /api/events` (`:59`): `Last-Event-ID` must match `[0-9]{1,19}-[0-9]{1,19}` else 400; `text/event-stream`, `Cache-Control: no-store`, `X-Accel-Buffering: no`.
- `POST /api/calls/{sid}/token` (`:95`): body `{action: "transfer"|"hangup"}`; transfer returns `issue_approval`; hangup stores `scamshield:hangup:<sha256(sid\0token)>` with TTL; response `Cache-Control: no-store`.
- `POST /api/calls/{sid}/transfer` (`:110`), `/hangup` (`:117`, `redis.delete(hangup_key)` must return truthy), `/rose` (`:126`, `{enabled: StrictBool}`) all return 204.
- `call_errors()` (`:80`): `KeyError` to 404, `ValueError` to 409.

## Invariants
- Every stored or emitted event passes through `redact` (ADR-011). Bearer check is fail-closed (CS-002).
- Action credentials are single use: transfer via `approve_transfer`, hangup via `DEL` count.
- Auth failure is 401 before any state access.

## Internal Data Structures
Stream entries `{"event": json}`; Pydantic request models `TokenRequest`, `Credential` (token 1-128 chars), `RoseRequest`.

## Key Algorithms
Cursor-resumed blocking stream read; heartbeat on timeout.

## Component Interactions
CS-004 (machine), CS-006 (`transfer_call`, `hangup_call`), CS-002. `publish_call` is imported by CS-005 (`ws_relay.py:17`).

## Planned changes
1. **`events.py` (FR-014, ADR-013; done in PLAN-003).** New module with `STREAM` and `publish_call`, importing only `security.redact` (no import of `twilio_webhooks`/`dashboard_api`), which breaks the cycle `dashboard_api -> twilio_webhooks -> dashboard_api`. `dashboard_api.py` keeps `from .events import STREAM, publish_call` so existing `dashboard_api.STREAM` and `publish_call` references (tests, CS-005) still resolve; `stream_events` stays in `dashboard_api`. CS-005 and CS-006 import from `events`.
2. **Shared client (ADR-016; implemented, PLAN-005).** `get_machine` calls `await machine.aclose()` (CS-004 item 3). SSE shares the pool (no dedicated client): `socket_timeout` is unset (redis-py default `None`), so `xread block=15000` is safe, and each open stream holds one pooled connection.
3. **Error mapping (ADR-014/016).** Implemented in PLAN-004: `call_errors` maps `TwilioCallError` to 502 "Twilio call update failed" for transfer (credential already consumed) and hangup (state already closed; retried twice in CS-006). Implemented in PLAN-005: `StateContention` to 503 "Call state busy, retry" with `Retry-After: 1` (nothing committed). A hangup under contention does not reach this mapping: `hangup_call` swallows it, still sends the Twilio hangup and the dashboard returns 204. A missing `SENIOR_PHONE_NUMBER` on transfer still surfaces as 500 (out of scope).
4. **FR-015/FR-011 interplay.** No change to the `rose` handler: under the chosen Option B the relay's control poll sees `rose_active` in the persisted state and clears or re-arms its own disconnect deadline (CS-005 item 1). The handler still only calls `set_rose` and publishes.
5. **NFR-006.** Log `event=dashboard_action` with `action` and `call_ref`; never the token.
6. **NFR-002.4.** Stream retention (no TTL) is an open decision; the cap stays `maxlen=2000` (approximate).

## Traceability
| Requirement | Evidence |
|---|---|
| FR-012 | `dashboard_api.py:17-126` |
| FR-010 | `:110-123` |
| FR-011 control | `:126-132` |
| FR-014 publish (implemented, PLAN-003) | change 1 |
| NFR-002.2/.4 | `:29-42` |
| NFR-004.1 | `:42` (`maxlen=2000`) |
| NFR-004.4/.8 (implemented, PLAN-005) | changes 2, 3; `tests/test_resource_bounds.py::test_dashboard_contention_returns_503` |
