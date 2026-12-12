---
id: "NFR-003"
title: "Resilience: bounded timeouts with fail-closed fallback"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P0"
status: "accepted"
implementation_status: "partial"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py", "backend/app/classifier.py", "backend/app/twilio_webhooks.py"]
test_files: ["tests/test_ws_relay.py", "tests/test_classifier.py", "tests/test_rose_mode.py", "tests/test_disconnect.py"]
verification_method: "test"
---

# NFR-003: Resilience (ISO/IEC 25010 reliability)

## Requirements (implemented)
1. The relay SHALL close with 1008 if no setup message arrives within 15 s (`ws_relay.py:24,145-147`).
2. On caller silence the relay SHALL send one reprompt after 15 s, then `{"type":"end"}` (`ws_relay.py:157-245`).
3. Reply generation SHALL be bounded to 12 s (`ws_relay.py:25,72,109`) with `max_retries=0` and `max_tokens=120` (`ws_relay.py:37,40`).
4. The classifier call SHALL be bounded to 8 s with `max_retries=0` (`classifier.py:79`); on timeout or invalid output the reply SHALL fall back to the fixed FALLBACK line.
5. The relay SHALL poll for supersession, closure and Rose deadline every 0.25 s (`ws_relay.py:26`).

## Requirements (planned)
6. Twilio REST failures (Rose-expiry end, transfer) SHALL be handled without an unhandled 500. Currently unhandled. Retry policy: target TBD (open decision).
7. An SMS alert SHOULD NOT be lost when the send fails: the claim is currently consumed before send. Compensation policy: target TBD (open decision). The separate race where the close beat the alert is fixed (PLAN-001): alert tasks are awaited before `close_message`, bounded by `ALERT_WAIT_SECONDS=5` (`ws_relay.py`). Twilio client timeouts/retries remain planned (ADR-014).
