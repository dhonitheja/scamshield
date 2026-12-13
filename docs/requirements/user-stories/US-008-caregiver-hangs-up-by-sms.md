---
id: "US-008"
title: "Caregiver ends a call by SMS reply"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-009", "FR-010"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_adversarial.py", "tests/test_twilio_webhooks.py"]
epic: "caregiver-alerts"
---

# US-008: Caregiver ends a call by SMS reply

## Story
As a **family caregiver**, I want **to reply HANGUP <code> to terminate the call**, so that **I can end a suspicious call from my phone instantly**.

## Acceptance Criteria
- [ ] AC-1: Given an SMS from CAREGIVER_PHONE_NUMBER to TWILIO_PHONE_NUMBER with 'hangup <10hex>' in any letter case, when it is received, then the code is consumed via GETDEL, the relay is closed and the call is completed.
- [ ] AC-2: Given an SMS body of STOP, END or CANCEL, when it is received, then the call is not terminated.
- [ ] AC-3: Given an expired, replayed or other-call code, when it is received, then nothing happens and an empty TwiML 200 is returned.
- [ ] AC-4: Given an authenticated caregiver SMS, when it is processed, then the response is always empty TwiML with status 200; a wrong sender or bad signature gets 403 (twilio_webhooks.py:105-106).

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_adversarial.py::test_sms_bursts_and_reserved_commands | Given an SMS from CAREGIVER_PHONE_NUMBER to TWILIO_PHONE_NUMBER with 'hangup <10hex>' in any letter case, when it is received, then the code is consumed via GETDEL, the relay is closed and the call is completed. |
| AC-2 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay | Given an SMS body of STOP, END or CANCEL, when it is received, then the call is not terminated. |
| AC-3 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay (replay); tests/test_adversarial.py::test_hangup_code_expired_is_inert; tests/test_adversarial.py::test_hangup_code_bound_to_other_call_ends_only_that_call | Given an expired, replayed or other-call code, when it is received, then nothing happens and an empty TwiML 200 is returned. Note: replay, expired and other-call codes are all covered. A code for an already-closed call still sends the Twilio hangup to its own bound call (ADR-014 recovery path, unpinned). |
| AC-4 | tests/test_twilio_webhooks.py::test_authenticated_hangup_ignores_optouts_and_replay | Given an authenticated caregiver SMS, when it is processed, then the response is always empty TwiML with status 200; a wrong sender or bad signature gets 403 (twilio_webhooks.py:105-106). |
