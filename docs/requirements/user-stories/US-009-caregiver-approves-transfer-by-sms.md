---
id: "US-009"
title: "Caregiver approves a transfer to the senior by SMS"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-007", "FR-009", "FR-010"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_state_machine.py", "tests/test_twilio_webhooks.py"]
epic: "transfers"
---

# US-009: Caregiver approves a transfer to the senior by SMS

## Story
As a **family caregiver**, I want **to send APPROVE <code> <token> for a call that looks legitimate**, so that **the caller is connected to the senior only with my explicit, one-time consent**.

## Acceptance Criteria
- [ ] AC-1: Given a Review-band call with no new evidence, when approval is issued, then a token_urlsafe(32) token is stored only as a SHA-256 digest with TTL 1-300 s (default 120).
- [ ] AC-2: Given a valid APPROVE with the matching code and token from the caregiver number, when it is received, then the approval is committed before the Twilio call and the call is Dialed to SENIOR_PHONE_NUMBER only.
- [ ] AC-3: Given the token is reused, expired, or bound to a different callSid, when APPROVE is received, then it is rejected and no transfer occurs.
- [ ] AC-4: Given new evidence or higher risk arrives after issuance, when the token is later redeemed, then the token was revoked and redemption fails.
- [ ] AC-5: Given peak >= 70, latest turn unassessed, or call closed/transferred, when approval is requested, then issuance is blocked.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_state_machine.py::test_expired_or_closed_approvals_fail | Given a Review-band call with no new evidence, when approval is issued, then a token_urlsafe(32) token is stored only as a SHA-256 digest with TTL 1-300 s (default 120). Note: covers expiry only; digest-only storage and TTL validation are untested (none). |
| AC-2 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination | Given a valid APPROVE with the matching code and token from the caregiver number, when it is received, then the approval is committed before the Twilio call and the call is Dialed to SENIOR_PHONE_NUMBER only. |
| AC-3 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination | Given the token is reused, expired, or bound to a different callSid, when APPROVE is received, then it is rejected and no transfer occurs. |
| AC-4 | tests/test_state_machine.py::test_unassessed_turn_stale_result_and_new_evidence_at_same_score | Given new evidence or higher risk arrives after issuance, when the token is later redeemed, then the token was revoked and redemption fails. |
| AC-5 | tests/test_state_machine.py::test_high_risk_survives_reconnect_and_later_low_risk; tests/test_state_machine.py::test_unassessed_turn_stale_result_and_new_evidence_at_same_score | Given peak >= 70, latest turn unassessed, or call closed/transferred, when approval is requested, then issuance is blocked. |
