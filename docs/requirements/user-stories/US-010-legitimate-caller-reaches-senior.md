---
id: "US-010"
title: "Legitimate callers can be connected after approval"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "legitimate caller"
implements_fr: ["FR-003", "FR-007", "FR-010"]
implements_nfr: ["NFR-005"]
test_files: ["tests/test_twilio_webhooks.py", "tests/test_ws_relay.py"]
epic: "transfers"
---

# US-010: Legitimate callers can be connected after approval

## Story
As a **legitimate caller**, I want **the screener to treat me politely and let the caregiver connect me to the senior**, so that **I can reach the person I called without being mistaken for a scammer**.

## Acceptance Criteria
- [ ] AC-1: Given a caller with no scam signals, when the call proceeds, then risk stays in SCREENING and the screener streams short, polite replies.
- [ ] AC-2: Given the caregiver approves, when transfer executes, then the call is Dialed to the senior's fixed number.
- [ ] AC-3: Given the first reply is requested, when the screener LLM streams, then tokens reach the caller as they arrive rather than after full generation.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands | Given a caller with no scam signals, when the call proceeds, then risk stays in SCREENING and the screener streams short, polite replies. |
| AC-2 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination | Given the caregiver approves, when transfer executes, then the call is Dialed to the senior's fixed number. |
| AC-3 | none | Given the first reply is requested, when the screener LLM streams, then tokens reach the caller as they arrive rather than after full generation. |
