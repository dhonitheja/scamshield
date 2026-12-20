---
id: "FR-011"
title: "Time-bounded Grandma Rose containment"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/state_machine.py:97-120", "backend/app/ws_relay.py:81-95 (answer, rose prompt)", "backend/app/ws_relay.py:142-165 (end_call)", "backend/app/ws_relay.py:195-217 (control poll, Rose expiry branch)", "backend/app/personas.py:3-8"]
test_files: ["tests/test_rose_mode.py", "tests/test_adversarial.py::test_rose_toggle_at_last_second_cannot_extend_live_call", "tests/test_dashboard_api.py::test_rose_control_and_rejection", "tests/test_disconnect.py::test_rose_started_before_delay_lets_rose_end_call"]
depends_on: ["FR-003", "FR-005", "FR-006", "FR-012"]
implements: ["US-011", "US-013"]
spec_refs: ["IDEA.md §4 (Rose: 2 min default, 10 min hard max, enforced in code)"]
---

# FR-011: Time-bounded Grandma Rose containment

> **Amended by ADR-022 (2026-12-19):** the Grandma Rose persona is retired. The agent is neutral (no persona, no baiting), and the default duration and hard maximum are both 60 s (`CONTAINMENT_MAX_SECONDS`). Wherever this file says Rose, 2 min or 10 min, read containment agent, 60 s.

## Description
After containment (peak >= 70) a caregiver may enable a persona that keeps the scammer engaged for a bounded time. The limit is enforced in code.

## Requirements

### FR-011.1: Eligibility
`set_rose` SHALL require state CONTAINMENT and an attached relay; otherwise `ValueError`.

**Acceptance Criteria:**
- AC-1: Enabling on a SCREENING/REVIEW/closed call raises `ValueError` (HTTP 409 via FR-012.5 AC-1).

### FR-011.2: Duration and hard cap
Deadline SHALL be `min(now + duration, rose_started_at + 600)`, duration from `ROSE_DURATION_SECONDS` (default 120), must be an int >= 1.

**Acceptance Criteria:**
- AC-1: Default enable gives a 120 s deadline.
- AC-2: A configured duration > 600 yields cumulative 600 s at most.
- AC-3: Duration < 1 or non-int raises `ValueError`.

### FR-011.3: Re-enable and cumulative limit
Enabling while active SHALL be a no-op. After disable and re-enable, the cumulative cap measured from the first start SHALL still apply; once exhausted, enabling raises `ValueError`.

**Acceptance Criteria:**
- AC-1: Re-enable cannot extend the original deadline.
- AC-2: Enabling after the 600 s cap raises "Rose time limit reached".
- AC-3: Operating on an already-expired active Rose raises `ValueError`.

### FR-011.4: Persona replies
While `rose_active`, replies SHALL be streamed using `ROSE_PROMPT`, which forbids disclosing details and following payment/computer/dial instructions.

**Acceptance Criteria:**
- AC-1: Reply stream receives `system=ROSE_PROMPT` when Rose is active.
- AC-2: Rose has no transfer, hangup or destination capability.

### FR-011.5: Deadline enforcement
When the deadline elapses while the relay is alive, the loop SHALL cancel any reply, close the call (MESSAGE_CLOSED), send `{"type":"end"}`, update the Twilio call to completed, and close the socket. Disabling Rose SHALL cancel the in-flight Rose reply and re-arm the FR-015 disconnect timer (FR-015.1 AC-5); a contained call no longer stays up indefinitely once Rose is off.

**Acceptance Criteria:**
- AC-1: A reply being generated at the deadline is cancelled and the call ends.
- AC-2: Toggling at the last second cannot extend a live call.
- AC-3: With no caller speech after setup, the deadline still ends the call (`end_call(reason="rose_expired")`, one Twilio update). Covered by `tests/test_disconnect.py::test_rose_started_before_delay_lets_rose_end_call` and `tests/test_adversarial.py::test_rose_toggle_at_last_second_cannot_extend_live_call`; no new test in PLAN-008.

### FR-011.6: Manual only
Rose SHALL be started only by an authenticated caregiver action; no automatic trigger exists.

**Acceptance Criteria:**
- AC-1: High risk alone never sets `rose_deadline`.

Known gaps: enforcement only occurs while the relay socket is alive (no out-of-band timer); a Twilio REST failure on expiry is unhandled.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-011.1 | tests/test_rose_mode.py::test_rose_only_for_active_high_risk | state_machine.py:105-106 |
| FR-011.2 | tests/test_rose_mode.py::test_default_deadline_reconnect_reenable_and_hard_max | state_machine.py:98-115 |
| FR-011.3 | same | state_machine.py:107-118 |
| FR-011.4 | tests/test_rose_mode.py | ws_relay.py:73,90-91; personas.py:3-8 |
| FR-011.5 | tests/test_rose_mode.py::test_deadline_ends_call_during_generation; tests/test_disconnect.py::test_rose_started_before_delay_lets_rose_end_call; tests/test_adversarial.py::test_rose_toggle_at_last_second_cannot_extend_live_call | ws_relay.py:161-186 |
| FR-011.6 | none direct | state_machine.py:97-120 |
