---
id: "FR-008"
title: "Rate-limited caregiver SMS alerts with redacted evidence"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py `notify_risk`", "backend/app/state_machine.py:220-236", "backend/app/ws_relay.py:100-105"]
test_files: ["tests/test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate", "tests/test_adversarial.py::test_sms_bursts_and_reserved_commands", "tests/test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay", "tests/test_twilio_failures.py", "tests/test_adversarial.py::test_alert_sms_bodies_never_carry_caller_pii", "tests/test_adversarial.py::test_hangup_code_expired_is_inert"]
depends_on: ["FR-005", "FR-006", "FR-007"]
implements: ["US-007", "US-017"]
spec_refs: ["IDEA.md §4 (Review / Urgent alerts; redact before SMS)"]
---

# FR-008: Rate-limited caregiver SMS alerts with redacted evidence

## Description
`notify_risk` sends the caregiver at most one Review and one Urgent SMS per call, each carrying a call-bound command code.

## Requirements

### FR-008.1: Band selection
Urgent SHALL apply when `peak_risk >= 70`; Review when `current_risk >= 40` otherwise; below 40 no alert.

**Acceptance Criteria:**
- AC-1: Risk 39 sends nothing; 40-69 sends Review; peak >= 70 sends Urgent.

### FR-008.2: Rate limit
`claim_alert` SHALL atomically allow at most one Review (`40 <= current < 70`, `peak < 70`) and one Urgent per call, and none after close. The limit is at most one successful SMS per band: a send that fails before Twilio accepts it releases the claim (`release_alert`, ADR-014) so a later turn may retry; a duplicate is possible after an ambiguous timeout (accepted risk).

**Acceptance Criteria:**
- AC-1: Repeated or concurrent notifications produce at most 1 successful Review and 1 successful Urgent SMS; after a failed pre-delivery send the next assessed turn re-sends once (tests/test_twilio_failures.py).
- AC-2: An unknown band raises `ValueError`.

### FR-008.3: Skipped when unconfigured
If `CAREGIVER_PHONE_NUMBER` is unset the alert SHALL be skipped before claiming.

**Acceptance Criteria:**
- AC-1: With the variable unset, no SMS is sent and no claim is consumed.

### FR-008.4: Command code
Each delivered alert SHALL carry a 10-hex-char uppercase code stored at `scamshield:sms:<sha256(code)>` mapping to the call SID (SET NX, TTL = approval TTL).

**Acceptance Criteria:**
- AC-1: Code matches `[0-9A-F]{10}`; key expires after the TTL.

### FR-008.5: Message content
The body SHALL include band, current and peak risk, the last evidence quote redacted and truncated to 120 characters with its turn id, and `Reply HANGUP <code>`. Review messages SHALL additionally include `APPROVE <code> <token>` when an approval can be issued.

**Acceptance Criteria:**
- AC-1: SMS contains no raw digits runs, phone numbers or emails from the quote. The quote is whitespace-collapsed, then redacted, then cut to 120 chars (`redact(" ".join(quote.split()))[:120]`), so digit groups split by double spaces or newlines are masked. Known gap: comma/slash-separated groups and spoken digits (ADR-011). The quote is caller-authored text and may include fake "Reply APPROVE" wording; it carries no authority because codes are hashed and call-bound.
- AC-2: Urgent SMS contains no APPROVE instruction or token.
- AC-3: If approval issue fails (ineligible), the Review SMS is sent with HANGUP only.

### FR-008.6: Phone validation
Phone settings SHALL be E.164 (`+[1-9][0-9]{6,14}`) else `RuntimeError`.

**Acceptance Criteria:**
- AC-1: A malformed number raises `RuntimeError`.

### FR-008.7: Delivery failure isolation
Alert delivery SHALL run as a background task; exceptions SHALL be logged without message content and SHALL NOT affect the call.

**Acceptance Criteria:**
- AC-1: A raising `send_sms` does not close the call or break the reply.

Known gap: the claim is consumed before sending, so a send failure loses that band's alert (tracked with NFR-003).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-008.1 | tests/test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate | twilio_webhooks.py `notify_risk` |
| FR-008.2 | same; tests/test_adversarial.py::test_sms_bursts_and_reserved_commands | state_machine.py:220-236 |
| FR-008.3 | none | twilio_webhooks.py `notify_risk` |
| FR-008.4 | tests/test_twilio_webhooks.py; tests/test_adversarial.py::test_hangup_code_expired_is_inert (TTL set, expired code inert) | twilio_webhooks.py `code_key`, `notify_risk` |
| FR-008.5 | tests/test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay; tests/test_adversarial.py::test_alert_sms_bodies_never_carry_caller_pii (Review and Urgent, 9 formats; AC-1 and AC-2) | twilio_webhooks.py `notify_risk` |
| FR-008.6 | none | twilio_webhooks.py `phone` |
| FR-008.7 | tests/test_twilio_failures.py::test_deliver_alert_logs_class_only | ws_relay.py `deliver_alert` |
