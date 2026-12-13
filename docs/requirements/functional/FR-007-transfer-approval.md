---
id: "FR-007"
title: "Single-use, short-lived transfer approval bound to callSid"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/state_machine.py:52-58", "backend/app/state_machine.py:187-218", "backend/app/state_machine.py:146-185"]
test_files: ["tests/test_state_machine.py", "tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination", "tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call", "tests/test_twilio_failures.py::test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds"]
depends_on: ["FR-005", "FR-006"]
implements: ["US-006", "US-009", "US-010", "US-013"]
spec_refs: ["IDEA.md §4 (every transfer needs authenticated single-use short-lived token bound to callSid, even for allowlisted numbers)"]
---

# FR-007: Single-use, short-lived transfer approval bound to callSid

## Description
Transfers require a caregiver-delivered bearer token. Caller ID and allowlists confer no authority.

## Requirements

### FR-007.1: Issue eligibility
`issue_approval` SHALL raise `ValueError` if `peak_risk >= 70`, the latest turn is unassessed (`turn_id != assessed_turn` or no assessed turn), or the call is closed/transferred.

**Acceptance Criteria:**
- AC-1: Each of the four ineligible conditions raises `ValueError`.
- AC-2: A successful issue sets state AWAITING_APPROVAL.

### FR-007.2: Token form and storage
The token SHALL be `secrets.token_urlsafe(32)`; only its SHA-256 digest SHALL be stored in Redis, with TTL equal to `token_ttl` (1-300 s, default 120).

**Acceptance Criteria:**
- AC-1: `CallStateMachine(token_ttl=0|301|non-int)` raises `ValueError`.
- AC-2: The raw token never appears in Redis keys or values.
- AC-3: The approval key expires after the TTL and redemption then fails.

### FR-007.3: Redemption
`approve_transfer` SHALL succeed only if `authenticated is True`, state is AWAITING_APPROVAL, the latest turn is assessed, peak < 70, and the digest matches via constant-time compare; success SHALL delete the digest (single use) and set APPROVED_TRANSFER. If the Twilio update then fails, `cancel_transfer` SHALL revert APPROVED_TRANSFER to the risk-derived state; the digest stays consumed (ADR-014, PLAN-010).

**Acceptance Criteria:**
- AC-1: `authenticated=False` (or any non-True) returns False.
- AC-2: Wrong token returns False; replay of a used token returns False.
- AC-3: A token issued for call A cannot approve call B.
- AC-4: `cancel_transfer` on an APPROVED_TRANSFER call returns it to SCREENING/REVIEW without restoring the token; on any other state it changes nothing (`tests/test_twilio_failures.py::test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds`).

### FR-007.4: Revocation
A new verified category, a risk increase, reconnect, a failed/unassessed new turn, or close SHALL revoke any outstanding approval.

**Acceptance Criteria:**
- AC-1: After a new turn begins, an earlier token cannot be redeemed until reassessed.
- AC-2: New evidence at an unchanged score revokes the token.

### FR-007.5: No authority from caller identity
No code path SHALL grant approval based on caller ID.

**Acceptance Criteria:**
- AC-1: A spoofed allowlisted/family caller ID cannot obtain or redeem approval (adversarial test).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-007.1 | AC-1: tests/test_state_machine.py::test_high_risk_survives_reconnect_and_later_low_risk (peak >= 70) and ::test_unassessed_turn_stale_result_and_new_evidence_at_same_score (unassessed turn); issue on closed/transferred call: untested | state_machine.py:187-199 |
| FR-007.2 | AC-1 (digest only) and AC-2 (TTL 1-300 validated): none; AC-3 (expiry): tests/test_state_machine.py::test_expired_or_closed_approvals_fail | state_machine.py:53-58,195 |
| FR-007.3 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination; tests/test_twilio_failures.py::test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds (AC-4) | state_machine.py:201-218 |
| FR-007.4 | tests/test_state_machine.py::test_unassessed_turn_stale_result_and_new_evidence_at_same_score | state_machine.py:179-182 |
| FR-007.5 | tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call | state_machine.py:202-204 |
