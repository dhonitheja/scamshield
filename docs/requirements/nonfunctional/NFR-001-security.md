---
id: "NFR-001"
title: "Security: signed webhooks, fail-closed auth, LLM without call authority"
type: "nonfunctional"
category: "security"
focus_track: "security"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/security.py", "backend/app/twilio_webhooks.py", "backend/app/ws_relay.py", "backend/app/state_machine.py", "backend/app/dashboard_api.py"]
test_files: ["tests/test_twilio_webhooks.py", "tests/test_dashboard_api.py", "tests/test_adversarial.py", "tests/test_state_machine.py", "tests/test_disconnect.py"]
verification_method: "test"
---

# NFR-001: Security (ISO/IEC 27001)

## Requirements
1. Every `/twilio/*` HTTP route SHALL return 415 for non-form content and 403 for an invalid Twilio signature (computed over PUBLIC_BASE_URL + raw path + query); 100% of unsigned requests rejected. Evidence: `security.py:41-49`.
2. The relay WebSocket SHALL verify the signature before accept and close with 1008 on failure. Evidence: `security.py:52`, `ws_relay.py:134`.
3. Dashboard endpoints SHALL require `Authorization: Bearer DASHBOARD_TOKEN`, compared with `hmac.compare_digest`; an unset token SHALL yield 401 (fail-closed). Evidence: `security.py:25-30`.
4. Inbound SMS SHALL be accepted only when From = CAREGIVER_PHONE_NUMBER and To = TWILIO_PHONE_NUMBER, else 403. Evidence: `twilio_webhooks.py:105-106`.
5. Transfer approval and hangup credentials SHALL be single-use (each credential consumable exactly once) and stored only as SHA-256 digests. Evidence: `state_machine.py:195,212`, `twilio_webhooks.py:51-52,116`.
6. The LLM SHALL have zero call authority: transfer, hangup and Rose SHALL be reachable only via authenticated dashboard or SMS paths, and transfer SHALL dial only SENIOR_PHONE_NUMBER. Evidence: `twilio_webhooks.py:88`.
7. A claimed caller ID SHALL NOT grant approval authority. Covered by `tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call`.

## Verification
pytest suites listed in test_files cover items 1-7.

## Open items
- Prompt injection through the real LLM path: closed (PLAN-008). `test_injected_model_output_through_real_sdk_path` stubs only `AsyncAnthropic` and runs the real `classify_turn`, `verify` and `stream_reply`; injected output gains no authority. The mocked-model case stays covered by `test_untrusted_speech_and_model_output_are_only_dialogue`.
