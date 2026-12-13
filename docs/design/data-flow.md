---
id: "ARCH-002"
title: "Data Flow"
type: "architecture"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "architecture-author-agent"
references_adrs: ["ADR-001", "ADR-002", "ADR-003", "ADR-004", "ADR-005", "ADR-006", "ADR-007", "ADR-008", "ADR-009", "ADR-010", "ADR-011", "ADR-012", "ADR-013", "ADR-014", "ADR-015", "ADR-016"]
---

# Data Flow: one screened call

Primary entry point: a Twilio inbound call. The public API is not a library call; it is `POST /twilio/voice` followed by the `/ws/relay` WebSocket. See [architecture-overview.md](architecture-overview.md) (ARCH-001) for components and [../ARCHITECTURE.md](../ARCHITECTURE.md) for product behavior. BUILT unless marked PLANNED. Anchors verified 2026-12-11.

## 1. Entry

1. Twilio posts to `/twilio/voice` (`twilio_webhooks.py:18-23`). The router dependency `require_twilio_form` (`security.py:41-49`) runs first: content type must be form-encoded (415), then the HMAC is checked against `public_origin() + raw_path + query` (403). No Redis is touched (ADR-010).
2. The handler returns TwiML `<Connect><ConversationRelay url=relay_url() interruptible="speech">` (`:20-23`). `relay_url()` is `wss://<PUBLIC_BASE_URL host>/ws/relay` (`config.py:15-16`).
3. Twilio opens the WebSocket. `valid_ws_signature` (`security.py:52-61`) tries wss and https, with and without trailing slash. Failure closes with 1008 before `accept` (`ws_relay.py:133-135`).
4. `POST /twilio/status` (signed, always 204). FR-014 BUILT (ADR-013, PLAN-003): terminal statuses call `close_message(sid, external=True)`, which closes, revokes approvals, clears Rose and detaches any live relay in one transaction and returns None if already closed. A snapshot result is published via `events.publish_call`; unknown SIDs create no state; non-terminal statuses are ignored.

## 2. Initialization

In `relay` (`ws_relay.py:131-268`):

1. Create `Conversation`, `relay_id = uuid4().hex`, empty `caller_turns` and `alerts` (`:137-143`).
2. Wait up to 15 s for the first frame; it must be `{"type":"setup","callSid":...}` or the socket closes 1008 (`:145-149`).
3. `machine = CallStateMachine.from_env()` returns a machine over the lifespan-owned shared Redis client (`owns_client=False`; implemented in PLAN-005, ADR-016).
4. `machine.attach(sid, relay_id)` (`state_machine.py:122-134`, `create=True`) in one `_update` transaction: reject if `MESSAGE_CLOSED` or `APPROVED_TRANSFER`; if a relay was already attached, bump `turn_id` (supersedes in-flight work); delete the approval key; recompute state with `risk_state()`; store `relay_id`.
5. Speak `GREETING` (`:153-154`) and `publish_call` a redacted assistant transcript event (`:155`).
6. Initialize timers: silence deadline 15 s, control poll every 0.25 s (`:156-159`).

## 3. Execution (per final caller prompt)

The loop waits on the reader and (when present) the reply task, with a computed wake time (`:183-190`). A `prompt` message with non-blank `voicePrompt` and `last is True` triggers (`:216-234`):

| Step | Code | Notes |
|------|------|-------|
| a. Cancel running reply | `cancel(reply)` `:224` | Barge-in by a new turn. |
| b. `turn_id = machine.begin_turn(sid, relay_id=relay_id)` | `:225`, `state_machine.py:136-144` | Atomic increment; raises `ValueError` if the relay is superseded or the call closed, which closes the socket with 1008 (`:250-251`). |
| c. Cancel previous assessment | `cancel(assessment)` `:226` | Stale results would also be dropped by `turn_id` checks. |
| d. `clean = redact(prompt)`; `caller_turns[turn_id] = clean` | `:268-269` | Redacted at ingress (ADR-015, NFR-002 item 6, implemented in PLAN-002), so classifier, `verify` and `apply_classification` share one string. |
| e. Publish user transcript (redacted) | `:228-229`, `dashboard_api.py:29-42` | `XADD` to `scamshield:dashboard:events`, `maxlen=2000`. |
| f. Start `assess` task | `:230` | See below. |
| g. Append `redact(prompt)` to history | `:231` | LLM history is always redacted. |
| h. Start `screened_answer` task | `:232-234` | Context copy excludes empty entries; `begin_speech` adds the playback slot. |

**Assessment** (`assess`, `:107-121`, 12 s overall, ADR-003/ADR-004):

1. `classify_turn(turn_id, turns)` (`classifier.py:66-90`): Anthropic `messages.parse` with the strict `Classification` schema, 8 s, `max_retries=0`; the model sees all caller turns and extracts `{category, turn_id, quote}` only.
2. `verify` (`classifier.py:49-59`): require latest turn and `POLICY_VERSION` match; drop signals whose normalized quote is not a substring of the cited turn.
3. `machine.apply_classification` then `_apply` (`state_machine.py:153-185`): drop if `turn_id != s.turn_id`, `<= assessed_turn` or call closed; merge evidence (per-category latest turn); `risk_score` sums distinct category weights, cap 100 (ADR-005); set `current_risk`, `peak_risk = max(...)`. Unless the state is `AWAITING_APPROVAL` with no new evidence and no risk increase, delete the approval key and set `state = risk_state()` (CONTAINMENT if peak >= 70, REVIEW if current >= 40, else SCREENING).
4. `publish_call(..., evidence=verified.signals)` with redacted quotes (`:114`).
5. Spawn `deliver_alert` as a tracked fire-and-forget task (`:115-117`). Any exception in the block returns `None`, leaving the turn unassessed (`:119-121`), which also blocks approval.

**Alert delivery** (`deliver_alert` `:100-104` then `notify_risk`, `twilio_webhooks.py:55-85`): choose band (Urgent if peak >= 70, Review if current >= 40); skip if no `CAREGIVER_PHONE_NUMBER`; `claim_alert` (one Review and one Urgent per call, refuses a closed call, `state_machine.py:220-236`); create a call-bound `SET NX EX` code under `scamshield:sms:` (`:68-71`); Review also issues an approval token (`issue_approval`, `:187-199`; ineligible calls skip it); SMS sent via `asyncio.to_thread` (`:85`). Errors are logged and swallowed.

**Reply** (`Conversation.screened_answer`, `ws_relay.py:85-97`): `await asyncio.shield(assessment)`, then pick by verified state:

| Verified result | Spoken |
|-----------------|--------|
| `None` (assessment failed or timed out) | `FALLBACK` |
| `rose_active` | streamed reply with `ROSE_PROMPT` |
| `CONTAINMENT` | fixed `CONTAIN` line |
| `REVIEW` | fixed `CLARIFY` line |
| otherwise | streamed reply with `SCREENER_PROMPT` (`stream_reply`, `:34-46`, `max_tokens=120`, 12 s bound, FALLBACK on error, `:70-83`) |

**Concurrent control loop** (`:161-180`, every 0.25 s): `machine.snapshot(sid)` (itself a write transaction, ADR-016 notes this); if `relay_id` changed or state is `MESSAGE_CLOSED`, close the socket; if Rose is active and past its deadline, `close_message(sid, relay_id=...)`, cancel the reply, send `{"type":"end"}`, `update_call(sid, status="completed")` via thread, close. If Rose was turned off, cancel the reply.

Other frames: `interrupt` cancels the reply and trims history to `utteranceUntilInterrupt` (`:204-212`); `error` closes 1011 and a second `setup` closes 1008 (`:213-215`); silence for 15 s triggers `REPROMPT`, a second silent interval sends `end` (`:237-245`).

**Caregiver actions during the call** (separate requests, same state machine):

- Dashboard: `POST /api/calls/{sid}/token` issues a transfer approval or a hangup credential (`dashboard_api.py:95-107`); `/transfer` runs `transfer_call` (`twilio_webhooks.py:88-94`: `approve_transfer(authenticated=True)` consumes the token and sets `APPROVED_TRANSFER`, then Twilio REST update with `<Dial>` to `SENIOR_PHONE_NUMBER`); `/hangup` deletes the hangup key then `hangup_call` (`:97-99`: `close_message` then REST `status=completed`); `/rose` calls `set_rose` (`state_machine.py:97-120`).
- SMS: `/twilio/sms` validates signature and `From`/`To`, accepts `HANGUP <code>` (GETDEL) or `APPROVE <code> <token>` (GET), then calls the same `hangup_call` / `transfer_call` (`twilio_webhooks.py:102-127`).
- The relay notices closure on the next poll and closes the socket.

BUILT FR-015 (ADR-012 Option B, PLAN-001): on every 0.25 s control poll where the persisted state is CONTAINMENT and Rose is off, the relay arms a relay-local `disconnect_deadline = loop.time() + DISCONNECT_DELAY_SECONDS` (default 45, valid 5-300) if none is set; it clears the deadline while Rose is active. When the deadline passes, `end_call(..., reason="disconnect")` waits up to `ALERT_WAIT_SECONDS=5` for pending alerts, calls `close_message(unless_rose=True)` (skipped only while Rose is active and before its deadline), then cancels the reply, sends `{"type":"end"}`, requests Twilio completion via `update_call` (failure logged by error class only) and closes the socket. Rose expiry uses the same `end_call` with `reason="rose_expired"`, which always closes.

## 4. Result assembly

There is no single return value. Results are:

- **Spoken text** frames `{"type":"text","token":...,"last":...}` accumulated in `Conversation.playback` (`:65-68`) and committed to history; on interrupt the entry is trimmed or dropped (`:58-63`).
- **Dashboard events**: JSON snapshots with redacted transcript and evidence on the Redis stream, read by `GET /api/events` (`dashboard_api.py:45-65`) using `XREAD` with `Last-Event-ID` cursor and a 15 s heartbeat; the Next.js page consumes it with `fetch` + Bearer (ADR-009).
- **Caregiver SMS**: risk text, redacted evidence, `HANGUP <code>` and for Review `APPROVE <code> <token>`.
- **Durable call record**: `CallSnapshot` JSON in Redis (TTL `CALL_STATE_TTL_SECONDS`, default 86400, refreshed on every write; implemented in PLAN-005, ADR-016).

## 5. Completion / cleanup

The `finally` block (after PLAN-001) runs on every exit (disconnect, error, silence end, supersession, Rose expiry):

1. Cancel reader, reply and assessment.
2. Wait for pending alert tasks with `asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)` (5 s, no cancel).
3. If attached, `close_message(sid, relay_id=relay_id)` (a no-op if another relay now owns the call), then publish the closing snapshot if this relay owned it.
4. Close the Redis client.

**Former race (FIXED by PLAN-001).** Before PLAN-001, `close_message` ran before alerts were gathered, so an alert task that had not yet claimed found the call `MESSAGE_CLOSED` and the SMS was silently lost. Step 2 now precedes step 3; regression test `tests/test_disconnect.py::test_urgent_claim_survives_close_race`. Residual: a claim slower than 5 s is still lost; a failed send releases the claim (`release_alert`, PLAN-004, NFR-003 item 7) so a later assessed turn re-sends.

Exceptions map to closes: `WebSocketDisconnect` ignored, `RedisError` 1011, `ValueError`/`KeyError`/`TimeoutError` 1008 (`:246-251`).

## 6. Sequence diagram

```
Caller   Twilio        FastAPI(relay)          Anthropic     Redis            Caregiver(SMS/Dashboard)
  |  call  |                |                      |            |                      |
  |------->| POST /twilio/voice (signed)           |            |                      |
  |        |--------------->| verify HMAC          |            |                      |
  |        |<---TwiML ConversationRelay------------|            |                      |
  |        | WS /ws/relay (signed)                 |            |                      |
  |        |--------------->| verify, accept       |            |                      |
  |        |--- setup{callSid} -->| attach(sid) ---------------->| WATCH/MULTI state   |
  |        |<-- text GREETING ----| publish(transcript) -------->| XADD                |
  | speaks |                |                      |            |                      |
  |------->|-- prompt(last) ->| begin_turn -------------------->| turn_id++           |
  |        |                |  caller_turns[t]=clean (redacted)|                      |
  |        |                |  publish(user, redacted) -------->| XADD                |
  |        |                |  task assess:        |            |                      |
  |        |                |   classify_turn ---->| parse      |                      |
  |        |                |   <-- signals -------|            |                      |
  |        |                |   verify quotes      |            |                      |
  |        |                |   apply_classification ---------->| WATCH/MULTI risk,   |
  |        |                |   publish(evidence) ------------->| XADD   state        |
  |        |                |   task deliver_alert:|            |                      |
  |        |                |    claim_alert ------------------>| (once per band)     |
  |        |                |    SMS via to_thread ------------------------------->| alert+code
  |        |                |  task screened_answer (awaits shield(assess))        |
  |        |                |   SCREENING: stream_reply -->| stream     |           |
  |        |<-- text tokens (or fixed CONTAIN / CLARIFY / FALLBACK)     |           |
  |<-------| TTS            |                      |            |                      |
  |        |                |  every 0.25 s: snapshot(sid) ---->| (superseded? closed? Rose deadline?)
  |        |                |                      |            |<-- /api token, hangup, rose, transfer
  |        |                |                      |            |<-- SMS HANGUP/APPROVE (verified)
  |        |<-- Update call: <Dial senior> | status=completed (REST via to_thread)
  |        |--- close / end --->| finally:         |            |                      |
  |        |                |   cancel tasks       |            |                      |
  |        |                |   close_message(relay_id) ------->| MESSAGE_CLOSED      |
  |        |                |   gather(alerts)   <== BUG: runs after close (alerts may be dropped)
  |        |                |   aclose Redis       |            |                      |
```

## 7. Data classification along the flow

| Data | Raw | Redacted | Where it goes |
|------|-----|----------|---------------|
| Caller prompt | `caller_turns` (memory), classifier input (Anthropic) today | LLM history, SSE, SMS evidence | PLANNED: all redacted (ADR-015) |
| Evidence quotes | in-memory `verified.signals` | stream, SMS (120 chars) | Redis stream, caregiver |
| Approval token | returned once by `issue_approval` | stored only as SHA-256 digest | SMS or dashboard to caregiver (ADR-006) |
| SMS code / hangup token | in message | `sha256(code)` / `sha256(sid\0token)` keys | Redis with TTL |
