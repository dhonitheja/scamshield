---
id: "US-018"
title: "Reconcile call state from Twilio status callbacks"
type: "user-story"
priority: "P2"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-014"]
implements_nfr: ["NFR-004"]
test_files: ["tests/test_status_callback.py::test_terminal_callback_closes_revokes_and_publishes_once", "tests/test_status_callback.py::test_unknown_or_missing_sid_creates_no_state", "tests/test_status_callback.py::test_non_terminal_statuses_change_nothing", "tests/test_status_callback.py::test_status_rejects_unsigned_and_tampered", "tests/test_status_callback.py::test_events_module_reexported", "tests/test_status_callback.py::test_terminal_callback_ends_live_relay_without_duplicate_event", "tests/test_status_callback.py::test_callback_after_relay_closed_does_not_republish", "tests/test_state_machine.py::test_close_message_external_is_idempotent_and_detaches", "tests/test_state_machine.py::test_close_message_default_unchanged"]
epic: "resilience"
---

# US-018: Reconcile call state from Twilio status callbacks

## Story
As an **operator/deployer**, I want **Twilio's call status callback to close state when a call ends or fails**, so that **state, dashboards and alerts do not show ghost calls after hangups outside the app**.

## Acceptance Criteria
- [x] AC-1: Given a signed /twilio/status callback with a terminal CallStatus, when it is received, then the call state is marked closed and the dashboard is updated.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_status_callback.py::test_terminal_callback_closes_revokes_and_publishes_once | Given a signed /twilio/status callback with a terminal CallStatus, when it is received, then the call state is marked closed and the dashboard is updated. |
