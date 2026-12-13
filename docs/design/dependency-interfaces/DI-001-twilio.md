---
id: "DI-001"
title: "Twilio: Voice TwiML, ConversationRelay, REST, Messaging, request validation"
type: "dependency-interface"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
package: "twilio"
version_constraint: ">=9,<10"
satisfies_fr: ["FR-001", "FR-002", "FR-007", "FR-008", "FR-009", "FR-010", "FR-014", "FR-015"]
satisfies_nfr: ["NFR-001", "NFR-003", "NFR-008"]
constrained_by_adrs: ["ADR-001", "ADR-007", "ADR-010", "ADR-014"]
---

# DI-001: Twilio

## Purpose
Telephony, speech relay and SMS. The Python package is used only for `RequestValidator` and the REST `Client`. TwiML is built by hand with `xml.etree` and the ConversationRelay WebSocket protocol is spoken directly with FastAPI. Installed: twilio 9.14.0.

## Classes, Methods and Functions Used
| Item | Where | Use |
|---|---|---|
| `twilio.request_validator.RequestValidator(token).validate(url, params, signature)` | `security.py:34-38` | HMAC-SHA1 check for form webhooks (`params` is the form) and the WS upgrade (`params={}`) |
| `twilio.rest.Client(sid, token, http_client=TwilioHttpClient(timeout=4))` | `twilio_webhooks.py` `client()` | One new client per REST call, 4 s SDK timeout (PLAN-004); a shared Twilio client is out of scope (ADR-016 / PLAN-005 shared only the Redis client) |
| `client.messages.create(from_, to, body)` | `:42-44` | Caregiver SMS (Messaging) |
| `client.calls(sid).update(status="completed")` / `update(twiml=...)` | `:47-48`, `:94`, `:99`, `ws_relay.py:174` | Hangup and transfer (`<Dial>`) via REST |
| TwiML `<Response><Connect><ConversationRelay url interruptible="speech"/></Connect></Response>` | `:18-23` | Voice webhook response, hand-built |
| TwiML `<Response><Dial>number</Dial></Response>` | `:92-94` | Transfer to `SENIOR_PHONE_NUMBER` |

## Data Exchanged
- Inbound webhooks (form-urlencoded): `/twilio/voice`, `/twilio/status` (`CallSid`, `CallStatus`; terminal values close the call, FR-014 implemented in PLAN-003), `/twilio/sms` (`From`, `To`, `Body`). Header `X-Twilio-Signature` over `PUBLIC_BASE_URL + path + query + sorted fields`.
- ConversationRelay WebSocket (JSON text frames). Twilio to server: `setup` (with `callSid`), `prompt` (`voicePrompt`, `last`), `interrupt` (`utteranceUntilInterrupt`), `error`. Server to Twilio: `{"type":"text","token":...,"last":bool}` and `{"type":"end"}`. Upgrade is signed (`ws_relay.py:133`, `security.py:52`), verified against `wss`/`https` URL variants with and without a trailing slash.
- REST: `calls(sid).update` takes `status` or `twiml`; errors raise `TwilioRestException`.
- Env: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `CAREGIVER_PHONE_NUMBER`, `SENIOR_PHONE_NUMBER`.

## Failure handling (ADR-014, NFR-003; implemented, PLAN-004)
`Client(..., http_client=TwilioHttpClient(timeout=4))` because `asyncio.wait_for` cannot stop a worker thread (requests applies the timeout per connect and per read). The `twilio_call` wrapper catches every exception (`TwilioRestException`, requests timeouts and connection errors, config `RuntimeError`/`KeyError`) and raises `TwilioCallError`; logs carry class and HTTP status only, and the `twilio.http_client` logger is pinned to WARNING because its INFO line prints SIDs. SMS command bodies use `HANGUP`/`APPROVE` only, never STOP/END/CANCEL (ADR-007).

## Why This Dependency
Twilio is the product's carrier and speech platform; ConversationRelay has no portable equivalent. The package surface in use is small. To replace the package alone: a ~20-line HMAC-SHA1 validator and `httpx` calls to the Calls and Messages REST endpoints. Replacing the platform would mean a new voice front end and WS protocol, and rewriting CS-005/CS-006.
