---
id: "FR-014"
title: "Twilio call status callback reconciles call state"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "planned"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py:26-28"]
test_files: ["tests/test_ws_relay.py::test_signed_form"]
depends_on: ["FR-001", "FR-006"]
implements: ["US-018"]
spec_refs: ["IDEA.md (status callback)"]
---

# FR-014: Twilio call status callback

## Description
GAP: `POST /twilio/status` is currently a signature-guarded 204 no-op. When a call ends outside the relay (provider drop, caregiver hangup, transfer leg), state and the dashboard are only reconciled if the WebSocket cleanup runs. This requirement defines the planned behavior.

Note: the listed test covers only the current signed 204 no-op (FR-014.1 AC-1); FR-014.2 and FR-014.3 have no tests yet.

## Requirements

### FR-014.1: Signed callback (current)
The endpoint SHALL validate the Twilio signature (FR-001.3 AC-1) and return 204.

**Acceptance Criteria:**
- AC-1: Valid signed POST returns 204; unsigned/tampered returns 403. (Implemented.)

### FR-014.2: Terminal status reconciliation (planned)
On `CallStatus` in {completed, failed, busy, no-answer, canceled} with a known `CallSid`, the server SHOULD call `close_message(sid)` and publish a dashboard event, so the call is MESSAGE_CLOSED, approvals are revoked, and Rose is cleared even if the relay never ran its cleanup.

**Acceptance Criteria:**
- AC-1: After a signed `completed` callback, `snapshot(sid).state == MESSAGE_CLOSED` and a dashboard event is published.
- AC-2: Outstanding approval tokens fail after the callback.
- AC-3: An unknown `CallSid` returns 204 without creating state.

### FR-014.3: Idempotence and non-terminal statuses (planned)
Repeated callbacks SHALL be idempotent; non-terminal statuses (`initiated`, `ringing`, `in-progress`) SHALL NOT change state.

**Acceptance Criteria:**
- AC-1: Two identical `completed` callbacks leave state unchanged after the first and return 204 both times.
- AC-2: `in-progress` leaves state unchanged.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-014.1 | tests/test_ws_relay.py::test_signed_form | twilio_webhooks.py:26-28 |
| FR-014.2 | none (planned) | not implemented |
| FR-014.3 | none (planned) | not implemented |
