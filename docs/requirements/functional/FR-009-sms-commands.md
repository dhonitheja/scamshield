---
id: "FR-009"
title: "Inbound caregiver SMS commands HANGUP and APPROVE"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py `sms`"]
test_files: ["tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay", "tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination", "tests/test_adversarial.py::test_sms_bursts_and_reserved_commands", "tests/test_twilio_failures.py", "tests/test_resource_bounds.py", "tests/test_adversarial.py::test_hangup_code_expired_is_inert", "tests/test_adversarial.py::test_hangup_code_bound_to_other_call_ends_only_that_call"]
depends_on: ["FR-007", "FR-008", "FR-010"]
implements: ["US-008", "US-009"]
spec_refs: ["IDEA.md §4 (HANGUP <call-code>, never END/STOP/CANCEL)"]
---

# FR-009: Inbound caregiver SMS commands

## Description
`POST /twilio/sms` accepts only `HANGUP <code>` and `APPROVE <code> <token>` from the configured caregiver number.

## Requirements

### FR-009.1: Channel binding
The request SHALL be rejected 403 unless `From == CAREGIVER_PHONE_NUMBER` and `To == TWILIO_PHONE_NUMBER`; an unset or invalid setting is an unconfigured channel and SHALL also return 403 (fail closed, before any Redis access, so no code is consumed). The Twilio signature guard (FR-001.3 AC-1) SHALL apply first.

**Acceptance Criteria:**
- AC-1: A different `From` or `To` returns 403 and performs no action.
- AC-2: Unset or invalid `CAREGIVER_PHONE_NUMBER` or `TWILIO_PHONE_NUMBER` returns 403 (not 500) and does not act on any command (tests/test_twilio_failures.py::test_sms_unconfigured_channel_403).

### FR-009.2: Grammar
The body SHALL be parsed as whitespace-split tokens; `HANGUP` requires exactly 2 tokens, `APPROVE` exactly 3; command word is case-insensitive; the code SHALL match `[0-9A-Fa-f]{10}`. Anything else SHALL be ignored.

**Acceptance Criteria:**
- AC-1: `hangup <code>` (lowercase) executes; extra whitespace is tolerated (untested).
- AC-2: Bare `HANGUP` and wrong token counts do nothing; non-hex or wrong-length codes do nothing (untested).

### FR-009.3: Reserved opt-out words
`STOP`, `END`, `CANCEL` (and any unrecognized word) SHALL never terminate or alter a call.

**Acceptance Criteria:**
- AC-1: STOP/END/CANCEL from the caregiver number leave the call open.

### FR-009.4: HANGUP single use
HANGUP SHALL consume the code with `GETDEL`, then run the hangup (FR-010). Expired, replayed, or unknown codes SHALL do nothing.

**Acceptance Criteria:**
- AC-1: A second HANGUP with the same code does nothing.
- AC-2: A code issued for call A never hangs up call B (covered by `test_hangup_code_bound_to_other_call_ends_only_that_call`).

### FR-009.5: APPROVE
APPROVE SHALL look up the call by code (non-consuming `GET`) and call `transfer_call` with the supplied token; single use is enforced by FR-007.

**Acceptance Criteria:**
- AC-1: A valid code+token transfers once; replay and wrong token do nothing.

### FR-009.6: Uniform response
All handled requests that pass auth SHALL return 200 with empty TwiML `<Response/>`; `KeyError`, `ValueError`, `RuntimeError` (missing `SENIOR_PHONE_NUMBER`) `TwilioCallError` (Twilio REST failure after `twilio_call` retries) and `StateContention` (WATCH retries exhausted, nothing committed; NFR-004.8, PLAN-005) SHALL be swallowed.

**Acceptance Criteria:**
- AC-1: Valid, invalid, and replayed commands return identical 200 bodies.

A Twilio REST failure returns `<Response/>`; a consumed HANGUP code or approval token stays consumed (ADR-014, `test_sms_hangup_retries_then_closes`, `test_sms_approve_failure_empty_twiml_token_consumed`).

Under `StateContention`, APPROVE never transfers (the code and token digest are untouched, so the caregiver can resend) and HANGUP still issues the Twilio hangup (`test_resource_bounds.py::test_sms_contention_is_fail_safe`).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-009.1 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay; tests/test_twilio_failures.py::test_sms_unconfigured_channel_403 | twilio_webhooks.py `sms` |
| FR-009.2 | none for whitespace tolerance and non-hex/wrong-length codes (untested); tests/test_adversarial.py::test_sms_bursts_and_reserved_commands covers other grammar cases (unverified per-case) | twilio_webhooks.py `sms` |
| FR-009.3 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay | twilio_webhooks.py `sms` |
| FR-009.4 | replay: tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay; expired: tests/test_adversarial.py::test_hangup_code_expired_is_inert; other-call: tests/test_adversarial.py::test_hangup_code_bound_to_other_call_ends_only_that_call | twilio_webhooks.py `sms` |
| FR-009.5 | tests/test_twilio_webhooks.py::test_approval_call_binding_single_use_and_fixed_destination | twilio_webhooks.py `sms` |
| FR-009.6 | tests/test_twilio_webhooks.py; tests/test_twilio_failures.py | twilio_webhooks.py `sms` |
