---
id: "CS-004"
title: "state_machine: Redis-backed deterministic call state"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/state_machine.py"]
satisfies_fr: ["FR-005", "FR-006", "FR-007", "FR-008", "FR-011", "FR-014", "FR-015"]
satisfies_nfr: ["NFR-001", "NFR-003", "NFR-004"]
constrained_by_adrs: ["ADR-001", "ADR-002", "ADR-005", "ADR-006", "ADR-008", "ADR-012", "ADR-013", "ADR-014", "ADR-016"]
---

# CS-004: state_machine

## Description
`CallStateMachine` is the only writer of per-call state. Every transition runs through `_update` as a WATCH/MULTI optimistic transaction (ADR-002). It owns the routing invariants of ADR-001 and the credential rules of ADR-006.

## Public Interface (current)
- `class CallState(StrEnum)` (`:17`): SCREENING, REVIEW, CONTAINMENT, AWAITING_APPROVAL, APPROVED_TRANSFER, MESSAGE_CLOSED.
- `@dataclass CallSnapshot` (`:27`): `state, current_risk, peak_risk, turn_id, assessed_turn, review_alert_claimed, urgent_alert_claimed, evidence: dict[str,int], relay_id, rose_started_at, rose_deadline`; property `rose_active` (`:41`, `rose_deadline is not None`); `risk_state()` (`:44`; peak >= 70 CONTAINMENT, current >= 40 REVIEW, else SCREENING).
- `CallStateMachine(redis_client, *, token_ttl=120)` (`:53`): `ValueError` unless integer 1-300.
- `from_env()` (`:59`): new `Redis.from_url(REDIS_URL or redis://localhost:6379/0)` per call.
- `async _update(call_sid, transition, *, create=False)` (`:63-88`): SID blank gives `ValueError`; keys `scamshield:{sha256(sid)}:state` and `:approval`; `while True` with `WatchError` retry; an expired approval digest demotes AWAITING_APPROVAL to `risk_state()`; unconditional `pipe.set(key, json)` with no expiry.
- `start`, `snapshot` (`:90`, `:94`), `set_rose(call_sid, *, enabled, duration_seconds=None)` (`:97`), `attach(call_sid, relay_id)` (`:122`), `begin_turn(call_sid, *, relay_id=None) -> int` (`:136`), `apply_risk` (`:146`), `apply_classification(call_sid, result, caller_turns)` (`:153`), `_apply` (`:170`), `issue_approval(call_sid) -> str` (`:187`), `approve_transfer(call_sid, token, *, authenticated) -> bool` (`:201`), `claim_alert(call_sid, band) -> bool` (`:220`), `close_message(call_sid, *, relay_id=None) -> CallSnapshot` (`:238`).

## Invariants
- `turn_id` and `assessed_turn` reject stale or superseded classifier results (`:172-173`). `attach` on an existing `relay_id` bumps `turn_id` and deletes the approval key (`:126-129`).
- `peak_risk` is monotonic. `peak_risk >= 70` means CONTAINMENT permanently; `issue_approval` and `approve_transfer` refuse (`:192`, `:209`).
- Approval stored only as SHA-256 digest with Redis TTL; single use (`pipe.delete`); `authenticated is True` required (`:203`).
- `claim_alert` allows one Review and one Urgent per call and refuses a closed call (`:226-227`).
- Rose: only in CONTAINMENT with an attached relay (`:105`); cumulative budget `rose_started_at + 600` (`:112`).
- MESSAGE_CLOSED is terminal for `attach`, `begin_turn` and `_apply`.

## Internal Data Structures
JSON snapshot in `:state`; SHA-256 approval digest in `:approval` (TTL). `CallSnapshot(**json)` means new fields need defaults, and unknown fields crash older code in a rolling deploy.

## Key Algorithms
Optimistic transaction retry; risk banding; evidence merge (categories verified before the transcript window are kept, `:160-167`).

## Component Interactions
Called by CS-005 (per-socket lifecycle and poll), CS-006 (alerts, transfer, hangup, SMS), CS-007 (token, rose). Imports CS-003 (`verify`, `risk_score`).

## Planned changes (ship as one state-machine change, ADR-014/016; item 5 (ADR-012) already shipped in PLAN-001)
1. **Bounded retries (ADR-016, NFR-004.8).** Replace `while True` at `:70` with `for attempt in range(MAX_WATCH_RETRIES)` (10, jittered `asyncio.sleep`). Exhaustion raises a new `class StateContention(RuntimeError)`. CS-007 maps it to 503; CS-005 fails closed.
2. **State TTL (ADR-016, NFR-004.5).** `pipe.set(key, json.dumps(asdict(snapshot)), ex=ttl)` at `:84`, `ttl = int(os.getenv("CALL_STATE_TTL_SECONDS", "86400"))`, validated greater than 600 (Rose max). Refreshed on every write.
3. **Shared client with ownership (ADR-016, NFR-004.4).** `__init__` gains `owns_client: bool = True`; `from_env()` keeps its zero-arg signature (tests monkeypatch it) and returns a machine over the lifespan client with `owns_client=False`, falling back to a fresh client when no lifespan exists. Add `async aclose()` that closes only if owned. CS-005, CS-006 and CS-007 call `machine.aclose()` instead of `machine.redis.aclose()`.
4. **Read-only `snapshot()` (optional, ADR-016 "consider").** If adopted, implement as a plain `GET` plus the TTL-demotion rule, with no WATCH/SET, to remove the 4 writes/s/call contention from the 0.25 s poll. The demotion is computed in memory only.
5. **`close_message(..., unless_rose: bool = False)` (ADR-012; implemented, PLAN-001).** Inside `close` (`:239`), `if unless_rose and s.rose_active and time.time() < s.rose_deadline: return s` before any mutation. `rose_active` alone is not enough: it is `rose_deadline is not None` (`:41-42`) and stays true after the deadline passes, so the guard must also compare the clock. A Rose that has expired therefore never blocks the close, and Rose expiry always closes. The skip decides the TOCTOU between the relay deciding to disconnect and the caregiver turning Rose on under the WATCH. Callers detect the skip by checking `snapshot.state != MESSAGE_CLOSED`.
6. **`disconnect_at` (ADR-012 option A): REJECTED, does not apply.** Option B (relay-local timer, CS-005 item 1) was chosen at Design sign-off on 2026-12-11, so FR-015 adds no `CallSnapshot` field.
7. **`release_alert(call_sid, band)` (ADR-014, NFR-003.7; implemented, PLAN-004).** One `_update` transition (no snapshot field added). Clears `review_alert_claimed` or `urgent_alert_claimed` when delivery failed before send, unless the call is closed. Idempotent.
8. **`close_message(..., external=True)` for FR-014 (ADR-013; implemented, PLAN-003).** `external=True` closes inside the same `_update` transaction, returns `None` if the call was already closed (so the caller skips a duplicate dashboard event), and clears `relay_id` (detaching a live relay). An unknown SID raises `KeyError` (no `create`), which CS-006 maps to 204. Default behavior is unchanged. This replaces the earlier "no signature change / snapshot-first" design.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-005 bands | `state_machine.py:44-49`, `:170-185` |
| FR-006 atomic state | `:63-88`, `:122-144` |
| FR-007 approval | `:187-218` |
| FR-008 claim | `:220-236` |
| FR-011 Rose | `:97-120` |
| FR-014 (implemented, PLAN-003, via item 8); FR-015 (implemented, PLAN-001, via item 5 `unless_rose`) | `close_message` `:238`, items 5, 6, 8 above |
| NFR-004 (items 4, 5, 8 planned) | items 1-4 above |
