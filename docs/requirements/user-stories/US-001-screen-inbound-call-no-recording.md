---
id: "US-001"
title: "Screen inbound calls without recording"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "senior living alone"
implements_fr: ["FR-001", "FR-002"]
implements_nfr: ["NFR-001", "NFR-002"]
test_files: ["tests/test_ws_relay.py"]
epic: "call-screening"
---

# US-001: Screen inbound calls without recording

## Story
As a **senior living alone**, I want **every inbound call to be answered by an AI screener over a live voice session**, so that **unknown callers are screened before they can reach me and my calls are never recorded**.

## Acceptance Criteria
- [ ] AC-1: Given a validly signed POST to /twilio/voice, when Twilio requests call handling, then TwiML with <Connect><ConversationRelay url=wss://PUBLIC_BASE_URL/ws/relay interruptible="speech"> is returned and contains no <Record>.
- [ ] AC-2: Given a connected relay socket, when no setup message arrives within 15 s, then the socket is closed with code 1008.
- [ ] AC-3: Given an established session, when the caller interrupts the agent mid-reply, then the in-flight reply is cancelled and history is trimmed to the spoken prefix.
- [ ] AC-4: Given a closed or dropped socket, when the relay loop exits, then the relay message slot is closed (MESSAGE_CLOSED) and no reply task remains.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_ws_relay.py::test_signed_form | Given a validly signed POST to /twilio/voice, when Twilio requests call handling, then TwiML with <Connect><ConversationRelay url=wss://PUBLIC_BASE_URL/ws/relay interruptible="speech"> is returned and contains no <Record>. |
| AC-2 | none | Given a connected relay socket, when no setup message arrives within 15 s, then the socket is closed with code 1008. Note: test_setup_required does not exercise the 15 s timeout. |
| AC-3 | tests/test_ws_relay.py::test_interrupt_preserves_only_played_text | Given an established session, when the caller interrupts the agent mid-reply, then the in-flight reply is cancelled and history is trimmed to the spoken prefix. |
| AC-4 | tests/test_ws_relay.py::test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call | Given a closed or dropped socket, when the relay loop exits, then the relay message slot is closed (MESSAGE_CLOSED) and no reply task remains. |
