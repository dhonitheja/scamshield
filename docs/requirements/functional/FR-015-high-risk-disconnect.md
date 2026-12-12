---
id: "FR-015"
title: "High-risk calls are disconnected automatically"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "orchestrator (scope added at Define sign-off)"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py (disconnect_delay, ALERT_WAIT_SECONDS, end_call, arming rule, finally)", "backend/app/state_machine.py (close_message)"]
test_files: ["tests/test_disconnect.py", "tests/test_state_machine.py", "tests/test_twilio_failures.py"]
depends_on: ["FR-003", "FR-005", "FR-006", "FR-008", "FR-010", "FR-011"]
implements: ["US-020"]
spec_refs: ["IDEA.md §4.3 (High band: disconnect / block senior connection permanently)"]
---

# FR-015: High-risk calls are disconnected automatically

## Description
Implemented (PLAN-001). Before this, a call that reaches High risk (`peak_risk >= 70`) is contained but never ended. The relay speaks the fixed `CONTAIN` line on every later turn, transfer is blocked and the Urgent SMS is sent, but the scam caller stays on the line until they hang up, go silent, or a caregiver hangs up by SMS or dashboard. IDEA.md §4.3 requires the High band to disconnect. Added at the Define sign-off on 2026-12-11.

Optional Grandma Rose containment (FR-011) remains the one exception: while Rose is active, its own deadline (120 s default, 600 s cap) governs termination.

## Requirements

### FR-015.1: Disconnect after containment
When a verified assessment moves a call into CONTAINMENT, application code SHALL speak the `CONTAIN` line and, after a disconnect delay, end the call unless Rose has been turned on in the meantime. Ending the call means: mark it MESSAGE_CLOSED, send `{"type":"end"}`, and update the Twilio call to `completed`.

Rose can only be turned on once a call is in CONTAINMENT (FR-011.1, `state_machine.py:105`), so the disconnect delay is the only window in which a caregiver can start Rose. The delay SHALL therefore be long enough to start Rose from the dashboard. A zero delay would make FR-011 unreachable. The delay is `DISCONNECT_DELAY_SECONDS`, default 45 s, valid 5-300 (invalid values raise).

The Urgent alert claim (FR-008, `claim_alert`) SHALL be awaited, for up to `ALERT_WAIT_SECONDS=5` (bounded, see NFR-003 item 7), before the call is marked MESSAGE_CLOSED, because `claim_alert` refuses closed calls (`state_machine.py:226-227`).

A relay that reattaches (FR-006) to a call already in CONTAINMENT, with Rose inactive, SHALL apply the same disconnect rule. Reattach arms a fresh delay.

**Acceptance Criteria:**
- AC-1: Given a call whose verified assessment reaches `peak_risk >= 70`, when the disconnect delay passes after the CONTAIN line with Rose still inactive, then the relay sends `{"type":"end"}`, calls `update_call(sid, status="completed")` exactly once, and the state is MESSAGE_CLOSED.
- AC-2: Given `CAREGIVER_PHONE_NUMBER` is configured, when the call is disconnected, then the Urgent SMS was claimed before the state became MESSAGE_CLOSED and its send was attempted (FR-008); termination SHALL NOT suppress it. With no caregiver number, no alert is claimed (FR-008.3) and the disconnect still happens.
- AC-3: Given a call in CONTAINMENT, when the caregiver turns Rose on before the disconnect delay passes, then FR-015 does not end the call, and the Rose deadline (FR-011) ends it.
- AC-4: Given a relay reattaches to a call already in CONTAINMENT with Rose inactive, when it attaches, then the disconnect rule applies to it with a fresh delay.
- AC-5: Given Rose is turned off before its deadline (FR-011.3), when it is turned off, then the disconnect rule applies again with a fresh delay, so a contained call never stays up indefinitely.

### FR-015.2: Deterministic authority
Only application code SHALL trigger the disconnect. It is driven by verified state from the state machine, never by LLM output or caller text.

**Acceptance Criteria:**
- AC-1: Caller text or model output saying "hang up", "end the call" or similar, at a risk below 70, does not end the call.
- AC-2: A stale or superseded relay (FR-006) cannot trigger the disconnect for a call it no longer owns.

### FR-015.3: Failure handling
If the Twilio update fails (`end_call` calls `update_call` through the `twilio_call` wrapper with 2 attempts, so a failed end gets one more try; `update_call` is called exactly once on success), the call SHALL still be MESSAGE_CLOSED in state, the socket SHALL close, and the failure SHALL be logged without PII.

**Acceptance Criteria:**
- AC-1: Given `update_call` raises, it is attempted twice, the state is still MESSAGE_CLOSED and the relay socket closes (tests/test_twilio_failures.py::test_end_call_through_wrapper).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-015.1 | tests/test_disconnect.py::test_contained_call_disconnects_after_delay (AC-1), ::test_urgent_claim_survives_close_race (AC-2), ::test_rose_started_before_delay_lets_rose_end_call (AC-3), ::test_reattach_to_contained_call_disconnects (AC-4), ::test_rose_off_rearms_disconnect (AC-5), ::test_disconnect_delay_env_bounds; tests/test_state_machine.py::test_close_message_unless_rose_guard | ws_relay.py `disconnect_delay`, arming rule (`disconnect_deadline`), `end_call`, `finally`; state_machine.py `close_message` |
| FR-015.2 | tests/test_disconnect.py::test_hangup_words_below_70_do_not_disconnect (AC-1), ::test_stale_relay_cannot_disconnect (AC-2) | ws_relay.py `end_call`; state_machine.py `close_message(relay_id=...)` |
| FR-015.3 | tests/test_disconnect.py::test_update_call_failure_still_closes_and_logs_without_pii; tests/test_twilio_failures.py::test_end_call_through_wrapper | ws_relay.py `end_call` (try/finally) |
