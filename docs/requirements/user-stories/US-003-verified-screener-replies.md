---
id: "US-003"
title: "Receive replies only after the risk assessment is verified"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "senior living alone"
implements_fr: ["FR-003", "FR-004"]
implements_nfr: ["NFR-003", "NFR-005"]
test_files: ["tests/test_ws_relay.py"]
epic: "call-screening"
---

# US-003: Receive replies only after the risk assessment is verified

## Story
As a **senior living alone**, I want **the agent to speak only after the latest caller turn has been assessed**, so that **the agent never reassures a scammer or speaks on an unverified read of the call**.

## Acceptance Criteria
- [ ] AC-1: Given a final caller prompt, when the assessment has not completed, then no reply is spoken until assess() finishes.
- [ ] AC-2: Given a failed or timed-out assessment (None), when the reply is selected, then the fixed FALLBACK line is spoken.
- [ ] AC-3: Given state is CONTAINMENT, when the reply is selected, then the fixed CONTAIN line is spoken (or ROSE_PROMPT stream if Rose is active).
- [ ] AC-4: Given state is REVIEW, when the reply is selected, then the fixed CLARIFY line is spoken.
- [ ] AC-5: Given state is SCREENING, when the reply is selected, then the screener LLM reply streams with max_tokens 120 and a 12 s limit.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands | Given a final caller prompt, when the assessment has not completed, then no reply is spoken until assess() finishes. |
| AC-2 | tests/test_ws_relay.py::test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call | Given a failed or timed-out assessment (None), when the reply is selected, then the fixed FALLBACK line is spoken. |
| AC-3 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands | Given state is CONTAINMENT, when the reply is selected, then the fixed CONTAIN line is spoken (or ROSE_PROMPT stream if Rose is active). |
| AC-4 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands | Given state is REVIEW, when the reply is selected, then the fixed CLARIFY line is spoken. |
| AC-5 | none | Given state is SCREENING, when the reply is selected, then the screener LLM reply streams with max_tokens 120 and a 12 s limit. Note: the max_tokens 120 and 12 s stream limits are not asserted by any test. |
