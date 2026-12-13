---
id: "FR-010"
title: "Transfer to fixed senior number and hangup execution"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py:55-89", "backend/app/twilio_webhooks.py:136-149"]
test_files: ["tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination", "tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay", "tests/test_dashboard_api.py::test_hangup_bound_and_single_use", "tests/test_twilio_failures.py", "tests/test_resource_bounds.py"]
depends_on: ["FR-006", "FR-007"]
implements: ["US-008", "US-009", "US-010", "US-013"]
spec_refs: ["IDEA.md §4 (deterministic call control, LLM never chooses destinations)"]
---

# FR-010: Transfer and hangup execution

## Description
Deterministic code executes call control by updating the live Twilio call via REST. These functions are the only code paths that change a live call.

## Requirements

### FR-010.1: Fixed transfer destination
`transfer_call` SHALL dial only `SENIOR_PHONE_NUMBER` (E.164-validated), never a number from caller speech, model output, or request data.

**Acceptance Criteria:**
- AC-1: The updated TwiML is `<Response><Dial>{SENIOR_PHONE_NUMBER}</Dial></Response>`.
- AC-2: Unset/malformed `SENIOR_PHONE_NUMBER` raises `RuntimeError` before any approval is consumed.

### FR-010.2: Approval before action
`transfer_call` SHALL redeem the approval (`authenticated=True`) before calling Twilio and SHALL raise `ValueError("Invalid approval")` if redemption fails, without calling Twilio.

**Acceptance Criteria:**
- AC-1: Invalid, expired, replayed, or wrong-call token causes no `update_call`.
- AC-2: A call with peak >= 70 cannot be transferred.

### FR-010.3: Hangup
`hangup_call` SHALL first close the call state (MESSAGE_CLOSED), then update the Twilio call with `status="completed"`.

**Acceptance Criteria:**
- AC-1: After hangup the state is MESSAGE_CLOSED and Twilio received `status=completed`.
- AC-2: If closing the state raises `StateContention` (NFR-004.8), the Twilio hangup is still issued (ending the call is the safe direction) and the dashboard returns 204; `/twilio/status` or the state TTL closes the state later (`test_resource_bounds.py::test_sms_contention_is_fail_safe`).
- AC-3: Transfer under contention is refused: `approve_transfer` raises before `update_call`, giving 503 on the dashboard and empty TwiML on SMS (`test_resource_bounds.py::test_dashboard_contention_returns_503`).

### FR-010.4: Non-blocking Twilio client
Blocking Twilio REST calls SHALL run via `asyncio.to_thread`.

**Acceptance Criteria:**
- AC-1: `update_call`/`send_sms` are invoked through `to_thread`.

### FR-010.5: Twilio credentials
The Twilio REST client SHALL be built from `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`. `client()` raises `KeyError` when `TWILIO_ACCOUNT_SID` is unset; the `twilio_call` wrapper converts any REST or config failure into `TwilioCallError` (ADR-014, PLAN-004), so the dashboard returns 502 (not a misleading 404) and `/twilio/sms` returns empty TwiML.

**Acceptance Criteria:**
- AC-1: A Twilio REST failure (including timeout or unset `TWILIO_ACCOUNT_SID`) on dashboard transfer or hangup returns 502, never 404 or an unhandled 500 (tests/test_twilio_failures.py). The credential stays consumed; a failed hangup leaves the state closed; transfer is attempted once.
- AC-2: After a failed transfer the state is the risk-derived SCREENING/REVIEW (not `APPROVED_TRANSFER`), a new approval can be issued, and a retry succeeds (PLAN-010).
- AC-3: After a successful transfer update the dashboard receives an `APPROVED_TRANSFER` event; a publish failure there is suppressed and does not change the 204.

Known gap: a missing `SENIOR_PHONE_NUMBER` on the dashboard transfer still returns 500 (nothing consumed; still open: not addressed by PLAN-005). A failed transfer keeps the token consumed but reverts the state (`cancel_transfer`) from `APPROVED_TRANSFER` to the risk-derived SCREENING/REVIEW and publishes it, so screening continues and a new approval can be issued (PLAN-010; `tests/test_twilio_failures.py::test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds`). Known gap (W-2): a read timeout after Twilio already applied the `<Dial>` looks like a failure, so a quick retry can dial the senior twice.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-010.1 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination; tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call | twilio_webhooks.py `transfer_call` |
| FR-010.2 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination; tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call| twilio_webhooks.py `transfer_call` |
| FR-010.3 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay | twilio_webhooks.py `hangup_call` |
| FR-010.4 | none | twilio_webhooks.py `twilio_call` |
| FR-010.5 | tests/test_twilio_failures.py | twilio_webhooks.py `client`, `twilio_call` |
