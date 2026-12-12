---
id: "NFR-002"
title: "Privacy: redaction on output paths, no recording, no raw transcripts at rest"
type: "nonfunctional"
category: "security"
focus_track: "security"
priority: "P0"
status: "accepted"
implementation_status: "partial"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/security.py", "backend/app/dashboard_api.py", "backend/app/twilio_webhooks.py", "backend/app/ws_relay.py", "backend/app/classifier.py"]
test_files: ["tests/test_dashboard_api.py", "tests/test_twilio_webhooks.py", "tests/test_ws_relay.py", "tests/test_adversarial.py"]
verification_method: "test"
---

# NFR-002: Privacy (ISO/IEC 27001 confidentiality)

## Requirements
1. `redact()` SHALL replace emails, `(ddd) ddd-dddd` numbers and 4+ digit runs with space/dot/dash separators with `[redacted]`. Evidence: `security.py:21-22`.
2. Redaction SHALL be applied to dashboard event transcript and evidence quotes (`dashboard_api.py:36,39`), the caregiver SMS evidence quote, truncated to 120 chars (`twilio_webhooks.py:75`), and caller prompts entering LLM history (`ws_relay.py:231`).
3. The service SHALL NOT record calls: voice TwiML SHALL contain no `<Record>` (`tests/test_ws_relay.py:63`).
4. The service SHALL NOT persist raw transcripts. Only redacted transcript events are retained, in the Redis stream `scamshield:dashboard:events`, capped at maxlen 2000 with no TTL (`dashboard_api.py:29-42`). Retention period for that stream: target TBD (open decision).
5. Raw caller turns SHALL exist only in per-session memory (`ws_relay.py:142,227`).
6. The classifier SHALL receive only redacted caller turns, and quote verification SHALL compare quotes against that same redacted text, so a verified quote never contains raw PII. Decided at the Define sign-off (2026-12-11): option (b). Status: planned. Today the classifier receives raw caller turns (`ws_relay.py:227` stores `caller_turns[turn_id] = prompt` unredacted).
7. The service SHOULD redact additional PII classes (names, addresses, spelled-out digits); target TBD (open decision).

## Verification
`test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay` asserts redaction in relay history and Redis keys. The Urgent SMS path is not yet asserted.
