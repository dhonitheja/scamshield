---
id: "US-013"
title: "Control calls from the dashboard"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-012", "FR-013", "FR-007", "FR-010", "FR-011"]
implements_nfr: ["NFR-001"]
test_files: ["dashboard/tests/caregiver-actions.test.jsx", "tests/test_adversarial.py", "tests/test_dashboard_api.py"]
epic: "dashboard"
---

# US-013: Control calls from the dashboard

## Story
As a **family caregiver**, I want **buttons to transfer, hang up and enable Rose with single-use actions**, so that **I can act on a call even if I am not reading SMS**.

## Acceptance Criteria
- [ ] AC-1: Given a call below peak 70, when the caregiver requests a transfer token then POSTs /transfer, then the transfer executes once and the Transfer button is disabled at peak >= 70.
- [ ] AC-2: Given a hangup request with a used key, when it is repeated, then 409 is returned and no second action runs.
- [ ] AC-3: Given an unknown callSid, when an action is posted, then 404 is returned; invalid state returns 409.
- [ ] AC-4: Given a 401 response, when it reaches the UI, then the user is signed out.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call; dashboard/tests/caregiver-actions.test.jsx (transfer happy path, high-risk disabled) | Given a call below peak 70, when the caregiver requests a transfer token then POSTs /transfer, then the transfer executes once and the Transfer button is disabled at peak >= 70. |
| AC-2 | tests/test_dashboard_api.py::test_hangup_bound_and_single_use | Given a hangup request with a used key, when it is repeated, then 409 is returned and no second action runs. |
| AC-3 | none | Given an unknown callSid, when an action is posted, then 404 is returned; invalid state returns 409. Note: 409 on ineligible state is untested. |
| AC-4 | dashboard/tests/caregiver-actions.test.jsx::hangup confirms and a 401 during an action signs out; ::rejected access token signs out with a message | Given a 401 response, when it reaches the UI, then the user is signed out. |

Note: the disabled-button behavior and the transfer 502 recovery, 409 and 503 messages are covered by the dashboard tests (PLAN-010). A 409 from the API for an ineligible state remains untested on the backend.
