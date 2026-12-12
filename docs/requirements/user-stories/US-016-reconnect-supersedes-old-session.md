---
id: "US-016"
title: "Reconnected relay supersedes the old session"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-006", "FR-002"]
implements_nfr: []
test_files: ["tests/test_classifier.py", "tests/test_state_machine.py", "tests/test_ws_relay.py"]
epic: "resilience"
---

# US-016: Reconnected relay supersedes the old session

## Story
As an **operator/deployer**, I want **a new relay socket for the same call to take over cleanly**, so that **in-flight work from the dead socket cannot alter state**.

## Acceptance Criteria
- [ ] AC-1: Given an attached relay_id, when attach is called with a new relay_id, then turn_id is bumped and older results are rejected as stale.
- [ ] AC-2: Given the old socket's control poll runs, when supersession is detected, then the old socket closes.
- [ ] AC-3: Given the call is closed, when state is read, then closed state rejects further approvals and transfers.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_ws_relay.py::test_replaced_relay_cannot_update_or_close_active_call | Given an attached relay_id, when attach is called with a new relay_id, then turn_id is bumped and older results are rejected as stale. |
| AC-2 | tests/test_ws_relay.py::test_replaced_relay_cannot_update_or_close_active_call | Given the old socket's control poll runs, when supersession is detected, then the old socket closes. |
| AC-3 | tests/test_state_machine.py::test_expired_or_closed_approvals_fail | Given the call is closed, when state is read, then closed state rejects further approvals and transfers. |
