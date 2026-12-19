# ScamShield API

## HTTP webhooks

Twilio submits `application/x-www-form-urlencoded` requests with the `X-Twilio-Signature` header. The server validates the external URL, original query string and all submitted fields with Twilio's request validator. Invalid signatures receive HTTP 403. Unsupported content types receive HTTP 415. [Twilio request signing](https://www.twilio.com/docs/usage/security)

| Route | Typical fields | Success |
| --- | --- | --- |
| `POST /twilio/voice` | `CallSid`, `From`, `To` | 200 with `application/xml` TwiML |
| `POST /twilio/sms` | `From`, `To`, `Body` | 200 with empty TwiML for accepted, ignored or failed caregiver commands (including a Twilio failure or a missing `SENIOR_PHONE_NUMBER`); 403 for an unrecognized or unconfigured caregiver channel |
| `POST /twilio/status` | `CallSid`, `CallStatus` | 204 with an empty body, including on repeat delivery |

On a terminal `CallStatus` (`completed`, `failed`, `busy`, `no-answer` or `canceled`, matched exactly) the status callback closes the call state as `MESSAGE_CLOSED` and publishes one closing dashboard event; any relay still attached to that call exits within one control poll. Non-terminal statuses and unknown call SIDs are ignored and create no state. A Redis failure returns 500 so the error is visible to operators; Twilio does not retry voice status callbacks on 5xx by default, so the relay's own cleanup remains the primary close path. Twilio only calls this route when the phone number's "Call status changes" webhook (or a `StatusCallback`) is set to `https://<PUBLIC_BASE_URL>/twilio/status`; nothing in this service configures that for you.

For a service configured at `https://screen.example.org`, the inbound voice response is equivalent to

```xml
<Response>
  <Connect>
    <ConversationRelay url="wss://screen.example.org/ws/relay" interruptible="speech"/>
  </Connect>
</Response>
```

## Health

Unauthenticated, unsigned, and outside `/twilio` and `/api`. They expose no call data.

| Route | Success |
| --- | --- |
| `GET /healthz` | 200 `{"status":"ok"}` (liveness). |
| `GET /readyz` | 200 `{"status":"ready"}` when Redis answers PING within 1 s; 503 `{"status":"redis_unreachable"}` otherwise, including when no Redis client exists. |

## WebSocket protocol

Twilio connects to `/ws/relay` with its signature in the HTTP upgrade. The server checks it before accepting the socket. Each subsequent text frame contains one JSON object. [Twilio message reference](https://www.twilio.com/docs/voice/conversationrelay/websocket-messages)

| Twilio frame | Server behavior |
| --- | --- |
| `{"type":"setup","callSid":"CA123","sessionId":"VX123"}` | Required first frame. Starts a fresh conversation and sends the greeting. |
| `{"type":"prompt","voicePrompt":"I'm a neighbor.","last":true}` | Allocates a turn ID, publishes a redacted caller transcript, and assesses risk before selecting the reply. Partial transcripts update the idle timer without starting generation. |
| `{"type":"interrupt","utteranceUntilInterrupt":"May I have"}` | Cancels any outstanding reply and keeps exactly the supplied text in the current assistant turn. An empty string removes that turn. |
| `{"type":"error","description":"Provider error"}` | Closes the screening session with code 1011. |

The server sends incremental replies as text messages, preserving spaces between fragments. A final token ends the talk cycle.

```json
{"type":"text","token":"How do you know the resident?","last":false}
```

```json
{"type":"text","token":"","last":true}
```

## Timeouts and disconnects

| Condition | Result |
| --- | --- |
| Missing setup for 15 seconds, duplicate setup or malformed JSON | Socket closes with code 1008. |
| No caller speech for 15 seconds with no reply generating, or a blank final prompt | Server asks once if the caller is still there. |
| Second consecutive idle interval or blank final prompt | Server sends `{"type":"end"}` and closes normally. Caller speech resets the silence count. |
| Anthropic generation exceeds 12 seconds or the provider fails | Server finishes the talk cycle with a request to repeat the reason for the call. The caller can respond on the same socket. |
| Call in containment (peak risk at least 70) with Grandma Rose off for `DISCONNECT_DELAY_SECONDS` (default 45) | Server sends `{"type":"end"}`, requests Twilio call completion and closes. Enabling Rose cancels the timer; disabling Rose re-arms it. |
| Peer disconnects | Server cancels pending assessment and generation. The owning relay closes its Redis call state and publishes the closing snapshot. |

## Caregiver SMS

Each Review or Urgent alert includes a call code of ten hexadecimal characters. Review can also include a transfer token if the call is eligible. Each code maps to one call SID and expires after 120 seconds by default. The service reserves at most one successful alert of each band per call. If a send fails before Twilio accepts it, the reservation is released and a later assessed turn can send again, so a duplicate is possible after an ambiguous timeout.

| SMS body | Effect |
| --- | --- |
| `HANGUP <call-code>` | Consumes the code, closes call state and requests call completion through Twilio. |
| `APPROVE <call-code> <token>` | Redeems the call's current transfer credential and instructs Twilio to dial the configured senior number. |

The signed SMS form must come from `CAREGIVER_PHONE_NUMBER` and be addressed to `TWILIO_PHONE_NUMBER`. A mismatch, or an unset or invalid `CAREGIVER_PHONE_NUMBER` or `TWILIO_PHONE_NUMBER`, returns 403 before any code is consumed. If the Twilio update fails after a command is accepted, the response is still empty TwiML: a `HANGUP` code is consumed and the call state is closed (the end is attempted twice), and an `APPROVE` token is consumed with the state reverted to the risk-derived `SCREENING` or `REVIEW` so a new approval can be issued (transfer is attempted once). A missing `SENIOR_PHONE_NUMBER` returns empty TwiML and consumes nothing. Keywords and hexadecimal codes are case-insensitive. Transfer tokens are case-sensitive. The parser splits on whitespace and requires the exact argument count. Unknown commands, expired codes and invalid or replayed credentials return `<Response/>` without a new call update. END, STOP and CANCEL have no application hangup behavior. A 200 acknowledgment alone does not confirm a call action.

## Dashboard REST

Supply `Authorization: Bearer <DASHBOARD_TOKEN>` on every `/api` request, including the stream. A missing or incorrect token returns 401 and `WWW-Authenticate: Bearer`. Send POST bodies as `application/json`. Obtain the call SID from the event stream.

| Method and path | Request body | Success |
| --- | --- | --- |
| `POST /api/calls/{sid}/token` | `{"action":"transfer"}` or `{"action":"hangup"}` | 200, `{"token":"..."}`, with `Cache-Control: no-store`. |
| `POST /api/calls/{sid}/transfer` | `{"token":"..."}` | 204 after the Twilio call update. The server supplies the dial destination. 502 if the Twilio update fails (one attempt; the credential is consumed; the call returns to `SCREENING` or `REVIEW`, so the caregiver can request a new token and retry). A missing `SENIOR_PHONE_NUMBER` returns 500. |
| `POST /api/calls/{sid}/hangup` | `{"token":"..."}` | 204 after closing state and requesting call completion. 502 if the Twilio update fails after two attempts; the state is already closed and the credential consumed. |
| `POST /api/calls/{sid}/rose` | `{"enabled":true}` or `{"enabled":false}` | 204 after updating the active containment call and publishing its state. |
| `PUT /api/safeword` | `{"digits":"246810"}` (6-12 digits) | 204 after storing a salted hash; 422 for a bad value (the digits are not echoed). |

Action credentials are call-bound, single-use and short-lived (120 seconds by default). Transfer requires a completed assessment of the latest caller turn and peak risk below 70. A fresh transfer token replaces the previous one. A hangup credential is specific to that action. Rose takes a JSON boolean and requires an active containment relay. Re-enabling it cannot move the deadline past ten minutes from first activation.

Invalid request bodies return 422. A state lookup for an unknown call returns 404. An unavailable action or invalid, expired or consumed credential returns 409. Hangup first checks its credential, so an unmatched SID/token pair returns 409 before any call lookup. If call-state updates keep losing Redis WATCH races (10 attempts, nothing committed), the action returns 503 with `Retry-After: 1`; retry the request. The exception is hangup: it still ends the Twilio call and returns 204, and the call state is closed by the status callback or the state TTL.

For example, to approve a demo transfer from PowerShell, set `$sid` to the selected live call's SID and run the following with the backend accessible on port 8000.

```powershell
$headers = @{ Authorization = "Bearer $env:DASHBOARD_TOKEN" }
$call = "http://127.0.0.1:8000/api/calls/$sid"
$credential = Invoke-RestMethod -Method Post -Uri "$call/token" -Headers $headers -ContentType application/json -Body '{"action":"transfer"}'
Invoke-RestMethod -Method Post -Uri "$call/transfer" -Headers $headers -ContentType application/json -Body ($credential | ConvertTo-Json -Compress)
```

## Dashboard event stream

`GET /api/events` returns `text/event-stream` with `Cache-Control: no-store` and `X-Accel-Buffering: no`. Use a streaming client that supports bearer headers. The optional `Last-Event-ID` header is a Redis stream ID composed of two decimal parts of 1–19 digits separated by a hyphen. An invalid cursor returns 400. The default `0-0` replays retained entries from the start. On reconnect pass the last processed ID to receive subsequent events. After about 15 seconds without entries the service sends a heartbeat comment.

```text
id: 1734000000000-0
event: call
data: {"callSid":"CA123","state":"REVIEW","turn_id":2,"current_risk":45,"peak_risk":45,"rose_active":false,"evidence":[{"category":"suspicious_payment","turn_id":2,"quote":"buy gift cards"},{"category":"urgency_threat","turn_id":2,"quote":"right now"}]}

```

Every call event carries the SID, state, latest turn ID, current and peak scores (0–100), and Rose activity. State values are `SCREENING`, `REVIEW`, `CONTAINMENT`, `AWAITING_APPROVAL`, `APPROVED_TRANSFER` and `MESSAGE_CLOSED`. Events are snapshots published on relay or Rose activity and by REST actions: a transfer token request publishes `AWAITING_APPROVAL`, a successful transfer update publishes `APPROVED_TRANSFER`, and a failed one publishes the reverted state. A hangup or Rose action publishes its resulting snapshot as before. While a transfer is in flight the relay skips caller turns for up to 10 seconds, so no transcript events appear for them.

A transcript event adds `"transcript":{"role":"user","text":"My PIN is [redacted]"}`, or uses role `assistant`. An assessment event adds an `evidence` array, possibly empty, with a category, cited caller turn ID and redacted quote for each verified signal. Multiple events may share one turn ID. Use the SSE ID to resume. The stream is shared across calls and trimmed to approximately 2,000 entries.

For environment settings, scoring rules and the live-call procedure, see the [architecture guide](ARCHITECTURE.md).
