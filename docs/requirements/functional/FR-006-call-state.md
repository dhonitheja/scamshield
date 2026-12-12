---
id: "FR-006"
title: "Atomic Redis per-call state machine"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/state_machine.py:17-24", "backend/app/state_machine.py:52-95", "backend/app/state_machine.py:122-185", "backend/app/state_machine.py:238-247"]
test_files: ["tests/test_state_machine.py", "tests/test_classifier.py::test_reconnect_keeps_earlier_categories_and_rejects_late_result", "tests/test_ws_relay.py::test_replaced_relay_cannot_update_or_close_active_call"]
depends_on: []
implements: ["US-004", "US-005", "US-016", "US-019"]
spec_refs: ["IDEA.md §4"]
---

# FR-006: Atomic Redis per-call state machine

## Description
`CallStateMachine` keeps per-call state in Redis. Every transition runs through `_update` (WATCH/MULTI on the state key and approval key sharing a hashed-SID hash tag).

## Requirements

### FR-006.1: Atomic transitions
All transitions SHALL be optimistic transactions that retry on `WatchError` at most `MAX_WATCH_RETRIES = 10` times (jittered), then raise `StateContention` (a `RedisError`) with nothing committed; every write sets a TTL (`CALL_STATE_TTL_SECONDS`, default 86400); the call SID SHALL be a non-blank string, and keys SHALL be `scamshield:{sha256(sid)}:state|approval`.

**Acceptance Criteria:**
- AC-1: Concurrent redemptions/claims on one call yield exactly one winner.
- AC-2: Blank or non-string SID raises `ValueError`; unknown SID (non-create) raises `KeyError`.

### FR-006.2: States
States SHALL be SCREENING, REVIEW, CONTAINMENT, AWAITING_APPROVAL, APPROVED_TRANSFER, MESSAGE_CLOSED. An AWAITING_APPROVAL call whose approval key has expired SHALL revert to the risk-derived state.

**Acceptance Criteria:**
- AC-1: After the approval TTL passes, state equals `risk_state()`.

### FR-006.3: Stale-turn rejection
`begin_turn` SHALL increment `turn_id`. An assessment SHALL apply only if its turn equals `turn_id`, exceeds `assessed_turn`, and the call is not closed; otherwise it SHALL return `None` and change nothing.

**Acceptance Criteria:**
- AC-1: A late result for a superseded turn returns `None` and leaves risk unchanged.
- AC-2: A repeat apply for an already-assessed turn is ignored.

### FR-006.4: Reconnect supersession
`attach` with a new `relay_id` SHALL bump `turn_id`, delete any approval, and set the new relay as owner. `begin_turn`/`close_message` bound to a non-owning relay SHALL be rejected / no-op.

**Acceptance Criteria:**
- AC-1: In-flight assessment from the old relay returns `None` after reattach.
- AC-2: Old relay `begin_turn(relay_id=old)` raises `ValueError`; old relay `close_message` leaves call open.
- AC-3: `attach` on MESSAGE_CLOSED/APPROVED_TRANSFER raises `ValueError`.

### FR-006.5: Close
`close_message` SHALL set MESSAGE_CLOSED, delete the approval, and clear the Rose deadline.

**Acceptance Criteria:**
- AC-1: After close, `issue_approval`, `approve_transfer`, and `claim_alert` all refuse.

### FR-006.6: Idempotent start
`start` SHALL create-or-return the snapshot.

**Acceptance Criteria:**
- AC-1: Two `start` calls return equal state.

### FR-006.7: Redis configuration
The state machine SHALL connect using `REDIS_URL`, defaulting to `redis://localhost:6379/0`.

**Acceptance Criteria:**
- AC-1: With `REDIS_URL` unset, `from_env()` targets `redis://localhost:6379/0`.
- AC-2: With `REDIS_URL` set, that URL is used.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-006.1 | tests/test_state_machine.py::test_replacement_binding_authentication_and_atomic_single_use | state_machine.py `_update` |
| FR-006.2 | tests/test_state_machine.py::test_expired_or_closed_approvals_fail | state_machine.py:79-81 |
| FR-006.3 | tests/test_state_machine.py::test_unassessed_turn_stale_result_and_new_evidence_at_same_score; tests/test_adversarial.py::test_late_and_fabricated_evidence_cannot_change_assessment | state_machine.py:136-185 |
| FR-006.4 | tests/test_ws_relay.py::test_replaced_relay_cannot_update_or_close_active_call; tests/test_classifier.py::test_reconnect_keeps_earlier_categories_and_rejects_late_result | state_machine.py:122-144,238-245 |
| FR-006.5 | tests/test_state_machine.py::test_expired_or_closed_approvals_fail | state_machine.py:238-247 |
| FR-006.6 | none direct | state_machine.py:90-92 |
| FR-006.7 | none (untested) | state_machine.py:59-61 |

Note: the state key TTL and the bounded WatchError retry are implemented (NFR-004.5, .8; PLAN-005; `test_state_machine.py::test_state_ttl_set_and_refreshed_on_every_write`, `test_watch_retries_bounded_then_state_contention`). Known gap: keys written before the deploy get a TTL on their next write (no sweep).
