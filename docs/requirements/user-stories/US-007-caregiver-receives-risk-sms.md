---
id: "US-007"
title: "Caregiver receives a redacted Review or Urgent SMS alert"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-008"]
implements_nfr: ["NFR-002"]
test_files: ["tests/test_adversarial.py", "tests/test_twilio_webhooks.py"]
epic: "caregiver-alerts"
---

# US-007: Caregiver receives a redacted Review or Urgent SMS alert

## Story
As a **family caregiver**, I want **a text when a call looks risky, with the evidence and the commands to act**, so that **I can stop a scam in progress without being at the dashboard**.

## Acceptance Criteria
- [ ] AC-1: Given current risk in [40,70) and peak < 70, when notify_risk runs, then at most one Review SMS is sent containing a redacted evidence quote (<=120 chars), 'Reply HANGUP <code>' and 'APPROVE <code> <token>'.
- [ ] AC-2: Given peak risk >= 70, when notify_risk runs, then at most one Urgent SMS is sent with HANGUP <code> only and no APPROVE option.
- [ ] AC-3: Given concurrent notify_risk calls, when they race on claim_alert, then exactly one Review and one Urgent SMS per call are ever sent.
- [ ] AC-4: Given CAREGIVER_PHONE_NUMBER is unset, when a risk event occurs, then the alert is skipped without error.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate | Given current risk in [40,70) and peak < 70, when notify_risk runs, then at most one Review SMS is sent containing a redacted evidence quote (<=120 chars), 'Reply HANGUP <code>' and 'APPROVE <code> <token>'. |
| AC-2 | tests/test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate | Given peak risk >= 70, when notify_risk runs, then at most one Urgent SMS is sent with HANGUP <code> only and no APPROVE option. |
| AC-3 | tests/test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate; tests/test_adversarial.py::test_sms_bursts_and_reserved_commands | Given concurrent notify_risk calls, when they race on claim_alert, then exactly one Review and one Urgent SMS per call are ever sent. |
| AC-4 | none | Given CAREGIVER_PHONE_NUMBER is unset, when a risk event occurs, then the alert is skipped without error. |
