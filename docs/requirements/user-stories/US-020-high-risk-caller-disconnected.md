---
id: "US-020"
title: "High-risk callers are disconnected automatically"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "orchestrator (scope added at Define sign-off)"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-015"]
implements_nfr: ["NFR-001", "NFR-003"]
test_files: ["tests/test_disconnect.py", "tests/test_state_machine.py"]
epic: "containment"
---

# US-020: High-risk callers are disconnected automatically

## Story
As a **family caregiver**, I want **a call that reaches high scam risk to be ended automatically**, so that **the scammer can't keep working the line while I'm still reading the Urgent SMS**.

## Acceptance Criteria
- [x] AC-1: Given a call whose verified risk reaches 70 or more, when the disconnect delay passes after the containment line and I have not started Grandma Rose, then the call ends and its state is closed.
- [x] AC-2: Given my phone number is configured for alerts, when the call is disconnected, then I still receive the Urgent SMS for it.
- [x] AC-3: Given a contained call, when I start Grandma Rose before the disconnect delay passes, then the call continues until the Rose time limit ends it.
- [x] AC-4: Given a caller who says "hang up now" while risk is below 70, when the turn is processed, then the call is not ended.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_disconnect.py::test_contained_call_disconnects_after_delay | Given verified risk >= 70, when the disconnect delay passes after the containment line and Rose was not started, then the call ends and its state is closed. |
| AC-2 | tests/test_disconnect.py::test_urgent_claim_survives_close_race | Given a caregiver phone is configured, when the call is disconnected, then the Urgent SMS is still sent. |
| AC-3 | tests/test_disconnect.py::test_rose_started_before_delay_lets_rose_end_call; tests/test_state_machine.py::test_close_message_unless_rose_guard | Given a contained call, when Rose is started before the disconnect delay passes, then the Rose deadline ends the call. |
| AC-4 | tests/test_disconnect.py::test_hangup_words_below_70_do_not_disconnect | Given caller text "hang up now" below risk 70, when processed, then the call is not ended. |
