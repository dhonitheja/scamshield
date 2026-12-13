---
id: "NFR-002"
title: "Privacy: redaction on output paths, no recording, no raw transcripts at rest"
type: "nonfunctional"
category: "security"
focus_track: "security"
priority: "P0"
status: "accepted"
implementation_status: "partial"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/security.py", "backend/app/dashboard_api.py", "backend/app/twilio_webhooks.py", "backend/app/ws_relay.py", "backend/app/classifier.py"]
test_files: ["tests/test_dashboard_api.py", "tests/test_twilio_webhooks.py", "tests/test_ws_relay.py", "tests/test_adversarial.py", "tests/test_classifier.py"]
verification_method: "test"
---

# NFR-002: Privacy (ISO/IEC 27001 confidentiality)

## Requirements
1. `redact()` SHALL replace emails, `(ddd) ddd-dddd` numbers and 4+ digit runs with space/dot/dash separators with `[redacted]`. Evidence: `security.py:21-22`.
2. Redaction SHALL be applied to dashboard event transcript and evidence quotes (`dashboard_api.py:36,39`), the caregiver SMS evidence quote, truncated to 120 chars (`twilio_webhooks.py:75`), and caller prompts entering LLM history (`ws_relay.py:273`, from the single ingress `clean = redact(prompt)` at `:268`).
3. The service SHALL NOT record calls: voice TwiML SHALL contain no `<Record>` (`tests/test_ws_relay.py:63`).
4. The service SHALL NOT persist raw transcripts. Only redacted transcript events are retained, in the Redis stream `scamshield:dashboard:events`, capped at maxlen 2000 with no TTL (`dashboard_api.py:29-42`). Retention period for that stream: target TBD (open decision).
5. The raw `voicePrompt` SHALL exist only transiently inside the relay loop; `caller_turns`, LLM history and the dashboard transcript hold only `clean = redact(prompt)` (`ws_relay.py:268-273`).
6. The classifier SHALL receive only redacted caller turns, and quote verification SHALL compare quotes against that same redacted text, so a verified quote never contains raw PII. Decided at the Define sign-off (2026-12-11): option (b). Status: implemented in PLAN-002 (ADR-015). `ws_relay.py `relay` (`clean_prompt`)` stores `caller_turns[turn_id] = clean`; `classifier.py` bumps `POLICY_VERSION` to `"scamshield-v2"` (`:10`) and its system prompt (`:77`) states that `[redacted]` marks masked values. Evidence: `tests/test_adversarial.py::test_classifier_and_verify_receive_only_redacted_turns`, `::test_private_caller_data_redacted_through_relay_alert_and_replay`, `tests/test_classifier.py::test_v1_policy_result_rejected`, `::test_verify_against_redacted_turn`, `tests/test_ws_relay.py::test_redact_is_idempotent`.
7. The service SHOULD redact additional PII classes (names, addresses, spelled-out digits); target TBD (open decision). Partly implemented: `redact()` masks runs of 4+ spoken digit words or comma-separated digits (`test_spoken_and_comma_separated_codes_redacted`); "double"/"triple" and tens words remain open.
8. Whitespace SHALL be normalized before redaction so a digit group split by a double space, tab or newline is still one run. Implemented (PLAN-008, ADR-011/ADR-015 as-built): `ws_relay.clean_prompt` runs slice, drop the cut token, collapse whitespace, `redact`, cap at 1000 chars (stored caller turns are whitespace-normalized); `twilio_webhooks.notify_risk` builds the SMS quote as `redact(" ".join(quote.split()))[:120]`. Evidence: `tests/test_adversarial.py::test_alert_sms_bodies_never_carry_caller_pii` (`double_space_otp`, `newline_otp`). Known gaps (follow-up against ADR-011): comma- or slash-separated digit groups, spoken-word numbers and zero-width separators still bypass `redact()`.

## Verification
`test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay` asserts redaction in relay history and Redis keys; `test_classifier_and_verify_receive_only_redacted_turns` asserts the classifier and `verify` see only redacted turns. `test_alert_sms_bodies_never_carry_caller_pii` asserts Review and Urgent SMS bodies for 9 secret formats. implementation_status stays partial because items 4 (stream retention TBD) and 7 (additional PII classes) remain open.
