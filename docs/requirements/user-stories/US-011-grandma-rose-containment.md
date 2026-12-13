---
id: "US-011"
title: "Contain a confirmed scammer with time-bounded Grandma Rose"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-011", "FR-003"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_rose_mode.py"]
epic: "containment"
---

# US-011: Contain a confirmed scammer with time-bounded Grandma Rose

## Story
As a **family caregiver**, I want **to switch a contained call to the Rose persona for a limited time**, so that **the scammer's time is wasted safely and the call still ends on schedule**.

## Acceptance Criteria
- [ ] AC-1: Given a call in CONTAINMENT with an attached relay, when the caregiver enables Rose, then replies use ROSE_PROMPT and deadline=min(now+ROSE_DURATION_SECONDS, rose_started_at+600).
- [ ] AC-2: Given Rose is not in CONTAINMENT or no relay is attached, when enable is requested, then the request is rejected.
- [ ] AC-3: Given Rose is already enabled, when enable is requested again, then it is a no-op and the deadline is unchanged.
- [ ] AC-4: Given the deadline passes (even mid-generation), when the control poll runs (0.25 s), then the close message is sent, the relay ends and the call is completed.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_rose_mode.py::test_default_deadline_reconnect_reenable_and_hard_max | Given a call in CONTAINMENT with an attached relay, when the caregiver enables Rose, then replies use ROSE_PROMPT and deadline=min(now+ROSE_DURATION_SECONDS, rose_started_at+600). |
| AC-2 | tests/test_rose_mode.py::test_rose_only_for_active_high_risk | Given Rose is not in CONTAINMENT or no relay is attached, when enable is requested, then the request is rejected. |
| AC-3 | tests/test_rose_mode.py::test_default_deadline_reconnect_reenable_and_hard_max | Given Rose is already enabled, when enable is requested again, then it is a no-op and the deadline is unchanged. |
| AC-4 | tests/test_rose_mode.py::test_deadline_ends_call_during_generation | Given the deadline passes (even mid-generation), when the control poll runs (0.25 s), then the close message is sent, the relay ends and the call is completed. |
