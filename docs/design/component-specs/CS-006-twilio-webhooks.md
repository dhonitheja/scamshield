---
id: "CS-006"
title: "twilio_webhooks: voice TwiML, status, SMS alerts and commands, transfer and hangup"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/twilio_webhooks.py"]
satisfies_fr: ["FR-001", "FR-007", "FR-008", "FR-009", "FR-010", "FR-014", "FR-015"]
satisfies_nfr: ["NFR-001", "NFR-002", "NFR-003", "NFR-004", "NFR-006"]
constrained_by_adrs: ["ADR-001", "ADR-006", "ADR-007", "ADR-010", "ADR-013", "ADR-014", "ADR-016", "ADR-017"]
---

# CS-006: twilio_webhooks

## Description
Router `prefix="/twilio"` with `dependencies=[Depends(require_twilio_form)]` (`:15`). Hosts the TwiML voice endpoint, the status callback, caregiver SMS alerting and inbound commands, and the Twilio REST helpers. It must not import `dashboard_api` (import cycle with CS-007; see change 1, implemented in PLAN-003).

## Public Interface
- `POST /twilio/voice -> Response` (`:18-23`): `<Response><Connect><ConversationRelay url=relay_url() interruptible="speech"/></Connect></Response>`; no `<Record>`.
- `POST /twilio/status -> 204`: for `TERMINAL_STATUSES` (completed, failed, busy, no-answer, canceled) calls `close_message(sid, external=True)` and publishes via `events.publish_call` only if it returned a snapshot; unknown or missing SID is swallowed (no state created); non-terminal statuses are ignored (FR-014, PLAN-003).
- `POST /twilio/sms` (`:102-127`): 403 unless `From == CAREGIVER_PHONE_NUMBER` and `To == TWILIO_PHONE_NUMBER`; accepts only `HANGUP <10 hex>` (2 parts) and `APPROVE <10 hex> <token>` (3 parts); anything else returns empty `<Response/>`. HANGUP uses `getdel` (single-use), APPROVE uses `get`. Swallows `KeyError, ValueError, RuntimeError, TwilioCallError, StateContention` (uniform empty TwiML) and calls `machine.aclose()`.
- `phone(setting) -> str` (`:31`): E.164 regex, `RuntimeError` otherwise. `client() -> twilio.rest.Client` (`:38`). `send_sms(body)` (`:42`). `update_call(sid, **changes)` (`:47`). `code_key(code)` (`:51`, `scamshield:sms:` plus sha256).
- `async notify_risk(machine, sid, snapshot, signals)` (`:55-85`): band by `peak_risk >= 70` (Urgent) or `current_risk >= 40` (Review); skip when no caregiver number; `claim_alert`; `SET NX EX token_ttl` for the code; quote whitespace-collapsed, then redacted, then cut to 120 chars: `redact(" ".join(quote.split()))[:120]` (PLAN-008); Review also `issue_approval`; `to_thread(send_sms)`.
- `async transfer_call(machine, sid, token)` (`:88`): `approve_transfer(authenticated=True)` then `update_call(twiml=<Dial>SENIOR_PHONE_NUMBER)`. `async hangup_call(machine, sid)` (`:97`): `close_message` (a `StateContention` is swallowed) then `update_call(status="completed")` via `twilio_call` with 2 attempts.

## Invariants
- Dial target is always `SENIOR_PHONE_NUMBER`, never from caller or LLM text (ADR-001).
- Codes are call-bound with TTL; HANGUP code consumed before the Twilio call.
- Blocking SDK calls run via `asyncio.to_thread`.
- Signature required on every route here; SMS additionally pinned to sender and recipient numbers.

## Internal Data Structures
Redis `scamshield:sms:<sha256(code)>` maps to the SID (TTL = `machine.token_ttl`). No module state.

## Key Algorithms
Code generation loop with `SET NX` retry; claim-before-send alerting (ADR-007).

## Component Interactions
CS-002 (signature, redact), CS-001, CS-004. Used by CS-005 (`notify_risk`, `update_call`) and CS-007 (`transfer_call`, `hangup_call`).

## Planned changes
1. **FR-014 status handler (ADR-013; implemented in PLAN-003 as built: the already-closed flag is decided inside the `close_message(external=True)` transaction, not snapshot-first).** Original plan, kept for history: New `events.py` module (owned by CS-007) receives `STREAM` and `publish_call` (moved from `dashboard_api.py:18`, `:29`); `dashboard_api` re-exports them (`from .events import STREAM, publish_call`) because tests reference `dashboard_api.STREAM` and `dashboard_api.stream_events`. Replace the `status()` body at `:26-28`: take `CallSid` and `CallStatus` from `await request.form()`; if status is in {completed, failed, busy, no-answer, canceled}: `before = snapshot(sid)` (KeyError means 204, no state created), `after = close_message(sid)`, publish only when `before.state != MESSAGE_CLOSED`; always return 204. Non-terminal statuses return 204 untouched. Use `CallStateMachine.from_env()` and `aclose()`.
2. **NFR-003 Twilio wrapper (ADR-014; implemented, PLAN-004).** `async def twilio_call(fn, *args, attempts=1, **kw)` runs `fn` via `asyncio.to_thread` and converts any `Exception` into `TwilioCallError` (not a `ValueError`/`KeyError`/`RuntimeError` subclass, raised `from None`), logging `event=twilio_error` per attempt with op, attempt, `error_class` and HTTP status only. `client()` builds `Client(..., http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_SECONDS))` (4, a constant). The `twilio.http_client` logger is pinned to WARNING. Terminal end/hangup uses `attempts=2` (0.5 s backoff) and the state stays closed (fail-closed, FR-015.3). `transfer_call` uses one attempt; the credential stays consumed, the dashboard returns 502 (CS-007) and `/twilio/sms` returns empty TwiML. `/twilio/sms` returns 403 when the channel is unconfigured (checked before any Redis access) and catches `TwilioCallError` and `RuntimeError` (missing `SENIOR_PHONE_NUMBER`, raised before anything is consumed), so it never 500s after a consumed code.
3. **`release_alert` (ADR-014; implemented, PLAN-004).** In `notify_risk`, everything after a successful `claim_alert` is wrapped; on any exception before `send_sms` returns, `await machine.release_alert(sid, band)` (its own failure swallowed) and re-raise so CS-005 `deliver_alert` logs. The call-code key is kept so an ambiguous delivery's HANGUP still works. Prefer a duplicate over a lost Urgent.
4. **Urgent SMS before close (FR-015 AC-2).** No code change here; CS-005 `end_call(..., alerts, reason=...)` awaits `alerts` before `close_message`.
6. **NFR-004 / ADR-016 (implemented, PLAN-005).** `status` and `sms` call `machine.aclose()` (no-op on the shared client). `StateContention` joins the `sms` swallow tuple: APPROVE under contention never transfers (code and digest untouched, caregiver can resend). `hangup_call` swallows `StateContention` from `close_message` and still issues the Twilio hangup (fail-safe; accepted decision: the dashboard returns 204 and `/twilio/status` or the state TTL closes the state later). `/twilio/status` lets contention propagate as 500, like a Redis outage.
5. **NFR-006 (implemented, PLAN-006).** As built: `hangup_call` logs `call_closed reason=hangup` and `status` logs `call_closed reason=status_callback`, both with `call_ref` only. Known gaps: a hangup followed by socket teardown before the relay poll can log `call_closed` twice; `reason=hangup` is logged even if the call was already closed. `sms_sent`/`sms_failed` events were not added (not in PLAN-006 scope). Original plan: Log `event=sms_sent/sms_failed` with `band` and `call_ref` (hash prefix), never body, numbers or tokens.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-001 | `twilio_webhooks.py:15-23` |
| FR-007/FR-008 | `:55-85` |
| FR-009 | `:102-127` |
| FR-010 | `:88-99` |
| FR-014 (implemented, PLAN-003) | change 1; `status()` |
| NFR-001 | `:15`, `:105`, `:110-113` |
| NFR-002.2 | `:75` |
| NFR-003.6/.7 (implemented, PLAN-004) | changes 2, 3 |
| NFR-004.4/.8 (implemented, PLAN-005) | change 6; `tests/test_resource_bounds.py` |
