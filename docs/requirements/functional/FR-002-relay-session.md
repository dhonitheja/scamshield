---
id: "FR-002"
title: "ConversationRelay WebSocket session lifecycle"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py:24-31", "backend/app/ws_relay.py:49-70", "backend/app/ws_relay.py:131-268", "backend/app/security.py:52-61"]
test_files: ["tests/test_ws_relay.py", "tests/test_rose_mode.py"]
depends_on: ["FR-006", "FR-003"]
implements: ["US-001", "US-002", "US-015", "US-016"]
spec_refs: ["IDEA.md §4"]
---

# FR-002: ConversationRelay WebSocket session lifecycle

## Description
`/ws/relay` runs one `Conversation` per Twilio socket: authenticated upgrade, setup, greeting, turn handling, barge-in, silence handling, error mapping, and cleanup.

## Requirements

### FR-002.1: Authenticated upgrade
The server SHALL validate the Twilio signature on the upgrade before `accept()` and close with 1008 if invalid.

**Acceptance Criteria:**
- AC-1: Missing, wrong, or tampered signature headers close with code 1008 without sending messages.
- AC-2: Signature is accepted for wss/https schemes, with or without trailing slash.

### FR-002.2: Setup and greeting
The first message SHALL be a `setup` with a non-empty `callSid` within 15 s; otherwise close 1008. On setup the server SHALL attach the relay and send `GREETING` with `last: true`.

**Acceptance Criteria:**
- AC-1: A non-setup first message closes 1008.
- AC-2: A valid setup yields `{"type":"text","token":GREETING,"last":true}`.
- AC-3: A later `setup` or an `error` message closes the socket (1008 / 1011 respectively).

### FR-002.3: Final prompt handling
For each non-blank `prompt` with `last: true` the server SHALL cancel any in-flight reply, call `begin_turn`, store the redacted caller turn (`redact(prompt)`), start an assessment task, append the redacted prompt to LLM history, and start a screened reply. Non-final prompts SHALL NOT start a turn.

**Acceptance Criteria:**
- AC-1: Only `last: true` prompts invoke the classifier.
- AC-2: LLM history contains `redact(prompt)`, never digits runs/phones/emails in the clear.
- AC-3: Non-string `voicePrompt` closes 1008.
- AC-4: A final prompt while the state is APPROVED_TRANSFER is skipped (no reply, no error) so Twilio can swap in the `<Dial>`; any in-flight reply is cancelled and reset. After `TRANSFER_GRACE_SECONDS` (10, above the 4 s REST timeout) of skipping, the 1008 close applies (PLAN-010; `tests/test_ws_relay.py::test_caller_turn_during_transfer_keeps_session_open`, `::test_caller_turn_during_transfer_with_reply_in_flight`, `::test_stuck_transfer_ends_session_after_grace`). Known gap (W-4): caller speech in that window is neither assessed nor transcribed.

### FR-002.4: Barge-in
On `interrupt` the server SHALL cancel the active reply and trim the assistant history entry to `utteranceUntilInterrupt` (dropping it if empty).

**Acceptance Criteria:**
- AC-1: After interrupt, history holds only the spoken prefix.
- AC-2: Non-string `utteranceUntilInterrupt` closes 1008.

### FR-002.5: Silence handling
After 15 s without caller speech the server SHALL send one `REPROMPT`; after a further 15 s it SHALL send `{"type":"end"}` and close.

**Acceptance Criteria:**
- AC-1: Exactly one reprompt precedes `end`.
- AC-2: Caller speech resets the reprompt state.

### FR-002.6: Provider failure bounded
A reply generation SHALL be bounded to 12 s; on provider error or timeout the server SHALL speak `FALLBACK` with `last: true` and accept the next prompt.

**Acceptance Criteria:**
- AC-1: A stalled stream still ends the talk cycle with `last: true`.
- AC-2: An empty model output speaks `FALLBACK`.

### FR-002.7: Error mapping and cleanup
`WebSocketDisconnect` SHALL end quietly; `RedisError` SHALL close 1011; `ValueError`/`KeyError`/`TimeoutError` SHALL close 1008. On exit the server SHALL cancel reader/reply/assessment tasks, await pending alerts, call `close_message(sid, relay_id)` (publishing only if this relay still owns the call), and close the Redis client.

**Acceptance Criteria:**
- AC-1: After disconnect the call state is MESSAGE_CLOSED and prior approvals are unusable.
- AC-2: A superseded relay's cleanup does not close the call or publish.
- AC-3: A stale relay (relay_id mismatch) closes its socket on the next 0.25 s control poll.

### FR-002.8: Single reader/reply
There SHALL be at most one reader task and one reply task per socket.

**Acceptance Criteria:**
- AC-1: A new final prompt cancels the previous reply before starting another.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-002.1 | tests/test_ws_relay.py::test_reject_unauthenticated_upgrade | ws_relay.py:133-135; security.py:52-61 |
| FR-002.2 | tests/test_ws_relay.py::test_setup_required | ws_relay.py:145-155,213-215 |
| FR-002.3 | test_relay_verifies_only_final_caller_turns_and_enforces_bands; test_screening_context_redacts_sensitive_numbers; test_caller_turn_during_transfer_keeps_session_open; test_caller_turn_during_transfer_with_reply_in_flight; test_stuck_transfer_ends_session_after_grace | ws_relay.py:216-234 |
| FR-002.4 | test_interrupt_preserves_only_played_text | ws_relay.py:58-63,204-212 |
| FR-002.5 | test_idle_caller_gets_one_reprompt_then_session_ends | ws_relay.py:237-245 |
| FR-002.6 | test_provider_timeout_finishes_turn_and_accepts_next_prompt | ws_relay.py:70-83 |
| FR-002.7 | test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call; test_replaced_relay_cannot_update_or_close_active_call | ws_relay.py:246-268 |
| FR-002.8 | covered indirectly (test_rose_mode::test_deadline_ends_call_during_generation) | ws_relay.py:181-196 |
