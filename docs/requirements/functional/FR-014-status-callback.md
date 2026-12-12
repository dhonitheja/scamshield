---
id: "FR-014"
title: "Twilio call status callback reconciles call state"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py", "backend/app/state_machine.py", "backend/app/events.py"]
test_files: ["tests/test_status_callback.py::test_terminal_callback_closes_revokes_and_publishes_once", "tests/test_status_callback.py::test_unknown_or_missing_sid_creates_no_state", "tests/test_status_callback.py::test_non_terminal_statuses_change_nothing", "tests/test_status_callback.py::test_status_rejects_unsigned_and_tampered", "tests/test_status_callback.py::test_events_module_reexported", "tests/test_status_callback.py::test_terminal_callback_ends_live_relay_without_duplicate_event", "tests/test_status_callback.py::test_callback_after_relay_closed_does_not_republish", "tests/test_state_machine.py::test_close_message_external_is_idempotent_and_detaches", "tests/test_state_machine.py::test_close_message_default_unchanged", "tests/test_resource_bounds.py::test_status_callback_contention_returns_500"]
depends_on: ["FR-001", "FR-006"]
implements: ["US-018"]
spec_refs: ["IDEA.md (status callback)"]
---

# FR-014: Twilio call status callback

## Description
`POST /twilio/status` reconciles call state when a call ends outside the relay (provider drop, caregiver hangup, transfer leg). Implemented in PLAN-003 (ADR-013). `status()` in `twilio_webhooks.py` calls `close_message(sid, external=True)` for terminal statuses and publishes via `events.py`.

## Requirements

### FR-014.1: Signed callback (implemented)
The endpoint SHALL validate the Twilio signature (FR-001.3 AC-1) and return 204.

**Acceptance Criteria:**
- AC-1: Valid signed POST returns 204; unsigned/tampered returns 403.

### FR-014.2: Terminal status reconciliation (implemented)
On `CallStatus` in {completed, failed, busy, no-answer, canceled} with a known `CallSid`, the server SHALL call `close_message(sid, external=True)` and publish a dashboard event, so the call is MESSAGE_CLOSED, approvals are revoked, and Rose is cleared even if the relay never ran its cleanup.

**Acceptance Criteria:**
- AC-1: After a signed `completed` callback, `snapshot(sid).state == MESSAGE_CLOSED` and a dashboard event is published.
- AC-2: Outstanding approval tokens fail after the callback.
- AC-3: An unknown `CallSid` returns 204 without creating state.
- AC-4: `StateContention` (NFR-004.8) returns 500 like a Redis outage, with the state unchanged and no closing event published; the state TTL is the backstop (`tests/test_resource_bounds.py::test_status_callback_contention_returns_500`).

### FR-014.3: Idempotence and non-terminal statuses (implemented)
Repeated callbacks SHALL be idempotent; non-terminal statuses (`initiated`, `ringing`, `in-progress`) SHALL NOT change state.

**Acceptance Criteria:**
- AC-1: Two identical `completed` callbacks leave state unchanged after the first and return 204 both times.
- AC-2: `in-progress` leaves state unchanged.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-014.1 | tests/test_status_callback.py::test_status_rejects_unsigned_and_tampered | twilio_webhooks.py `status` |
| FR-014.2 | tests/test_status_callback.py::test_terminal_callback_closes_revokes_and_publishes_once, test_unknown_or_missing_sid_creates_no_state, test_terminal_callback_ends_live_relay_without_duplicate_event | twilio_webhooks.py `status`, state_machine.py `close_message`, events.py |
| FR-014.3 | tests/test_status_callback.py::test_non_terminal_statuses_change_nothing, test_callback_after_relay_closed_does_not_republish; tests/test_state_machine.py::test_close_message_external_is_idempotent_and_detaches | state_machine.py `close_message` |
