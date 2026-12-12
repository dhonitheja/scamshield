---
id: "US-017"
title: "Sensitive data is redacted on every output path"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "partial"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "senior living alone"
implements_fr: ["FR-008", "FR-012"]
implements_nfr: ["NFR-002"]
test_files: ["tests/test_adversarial.py", "tests/test_dashboard_api.py", "tests/test_ws_relay.py"]
epic: "privacy"
---

# US-017: Sensitive data is redacted on every output path

## Story
As a **senior living alone**, I want **my SSN, card numbers, OTPs, phone numbers and emails never to be stored or forwarded**, so that **a scam attempt does not also become a data leak**. (Planned, NFR-002 item 6: the classifier will receive redacted caller turns. Today it receives raw turns, so this holds for LLM history, SMS, SSE and logs but not yet for the classifier input.)

## Acceptance Criteria
- [ ] AC-1: Given caller text containing emails, (ddd) ddd-dddd phones or 4+ digit runs with space/dot/dash separators, when it is redacted, then values are masked before LLM history, SMS evidence and SSE.
- [ ] AC-2: Given any call, when it runs end to end, then no audio is recorded.
- [ ] AC-3: Given any call, when transcript events are published, then no raw transcripts are stored at rest; redacted transcript events are kept only in a capped Redis stream.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay | Given caller text containing emails, (ddd) ddd-dddd phones or 4+ digit runs with space/dot/dash separators, when it is redacted, then values are masked before LLM history, SMS evidence and SSE. |
| AC-2 | tests/test_ws_relay.py::test_signed_form | Given any call, when it runs end to end, then no audio is recorded. |
| AC-3 | tests/test_dashboard_api.py::test_redacted_stream_and_resume | Given any call, when transcript events are published, then no raw transcripts are stored at rest; redacted transcript events are kept only in a capped Redis stream. |
