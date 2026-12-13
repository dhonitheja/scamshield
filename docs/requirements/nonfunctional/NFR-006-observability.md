---
id: "NFR-006"
title: "Observability: structured logs and health endpoint"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P2"
status: "accepted"
implementation_status: "partial"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/main.py", "backend/app/logging_setup.py", "backend/app/security.py", "backend/app/ws_relay.py", "backend/app/twilio_webhooks.py"]
test_files: ["tests/test_observability.py"]
verification_method: "test"
---

# NFR-006: Observability (ISO/IEC 25010 analysability)

## Current state
Items 1-2 are implemented (PLAN-006, ADR-017); item 3 (metrics) remains deferred.

## Requirements (implemented, PLAN-006)
1. `GET /healthz` returns 200 `{"status":"ok"}`. `GET /readyz` PINGs the shared Redis client, bounded by `READY_TIMEOUT_SECONDS` (1.0 s) in `main.py`: 200 `{"status":"ready"}`, or 503 `{"status":"redis_unreachable"}` (also when no client exists). Neither route needs auth or a signature, and neither logs on failure.
2. The service emits JSON-line logs (`backend/app/logging_setup.py`, stdlib only). Fields: `event`, key=value fields parsed from the message, then `ts`, `level`, `logger` (set last so they cannot be spoofed). Values are redacted (NFR-002) except `call_ref`, which is `sha256(sid)[:8]` and passes only when it fullmatches 8 hex chars. Free text is redacted and capped at 500 chars. Exceptions are logged as `error_class` only (no message, no traceback). Events: `signature_rejected` (`channel=form` in `security.require_twilio_form`, `channel=ws` in `ws_relay.relay`), `call_attached`, `call_closed` (`reason=disconnect|rose_expired` in `end_call`, `relay_exit` in the relay `finally` if not already ended, `hangup` in `twilio_webhooks.hangup_call`, `status_callback` in `twilio_webhooks.status`), `assessment_failed` (`error_class=`, in `ws_relay.assess`), plus the existing `twilio_error`, `end_call_failed`, `alert_failed`. `configure()` is idempotent, called at import of `main`, sets `backend.app` to INFO, and leaves the root level alone; `twilio.http_client` stays pinned to WARNING at import of `twilio_webhooks` (PLAN-004), not by `configure()`.

## Requirements (planned)
3. The service SHOULD expose a defined metric set with alert thresholds. DEFERRED (ADR-017): no metrics sink chosen.

## Evidence
`tests/test_observability.py` (12 tests; suite 166 passing). Code: `logging_setup.py` (`call_ref`, `JsonFormatter`, `configure`), `main.py` (`healthz`, `readyz`).

## Operating notes (accepted decisions)
- D1: uvicorn access logs stay plaintext and include `/api/calls/{sid}` paths. Run with `--no-access-log` in production.
- D2: health routes appear in OpenAPI. D3: no log on `/readyz` failure. D4: the existing `end_call_failed` and `alert_failed` lines carry no `call_ref`.

## Known gaps
- (a) Rare race: `hangup_call` followed by Twilio socket teardown before the relay's 0.25 s poll can log `call_closed` twice (`hangup` and `relay_exit`).
- (b) `hangup_call` logs `reason=hangup` even when the call was already closed.
- (c) The key=value parser truncates values containing spaces (ponytail limit: values without spaces).
- (d) uvicorn's own logs (startup, access, errors) are not JSON.
