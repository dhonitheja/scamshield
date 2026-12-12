---
id: "FR-010"
title: "Transfer to fixed senior number and hangup execution"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py:38-48", "backend/app/twilio_webhooks.py:88-99"]
test_files: ["tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination", "tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay", "tests/test_dashboard_api.py::test_hangup_bound_and_single_use"]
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

### FR-010.4: Non-blocking Twilio client
Blocking Twilio REST calls SHALL run via `asyncio.to_thread`.

**Acceptance Criteria:**
- AC-1: `update_call`/`send_sms` are invoked through `to_thread`.

### FR-010.5: Twilio credentials
The Twilio REST client SHALL be built from `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`. Current behavior (known gap): `client()` raises `KeyError` when `TWILIO_ACCOUNT_SID` is unset (twilio_webhooks.py:39). The SMS handler swallows that `KeyError` (twilio_webhooks.py:123) after the approval has been consumed or the call closed, and the dashboard maps it to a misleading 404 "Unknown call" (dashboard_api.py:84-85).

**Acceptance Criteria:**
- AC-1: With `TWILIO_ACCOUNT_SID` unset, `client()` raises `KeyError` and no call is updated (current behavior; untested). Desired: a distinct configuration error that is not swallowed or reported as 404 (planned).

Known gap: Twilio REST failures after approval commit propagate as 500 (see NFR-003).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-010.1 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination; tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call | twilio_webhooks.py:88-94 |
| FR-010.2 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination; tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call| twilio_webhooks.py:89-91 |
| FR-010.3 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay | twilio_webhooks.py:97-99 |
| FR-010.4 | none | twilio_webhooks.py:85,94,99 |
| FR-010.5 | none (untested) | twilio_webhooks.py:38-39 |
