---
id: "PLAN-001"
title: "FR-015 high-risk disconnect: relay-local timer and shared end_call"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-11"
author: "architect-planner-agent"
change_request: "Implement FR-015 / US-020 per accepted ADR-012 Option B: relay-local disconnect timer (DISCONNECT_DELAY_SECONDS, default 45, valid 5-300), shared end_call for Rose expiry and disconnect, unless_rose guard, alerts-before-close race fix."
addresses_fr: ["FR-015", "FR-011", "FR-008"]
addresses_nfr: ["NFR-001", "NFR-003", "NFR-002"]
addresses_us: ["US-020", "US-011", "US-007"]
constrained_by_adrs: ["ADR-001", "ADR-002", "ADR-003", "ADR-005", "ADR-007", "ADR-008", "ADR-011", "ADR-012"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-001: FR-015 high-risk disconnect timer and shared end_call

## Summary
End a CONTAINMENT call automatically `DISCONNECT_DELAY_SECONDS` (default 45 s) after it is contained unless Grandma Rose is active. A single `end_call` helper handles both Rose expiry and disconnect. The helper waits for the alert tasks before it closes the call, and the relay `finally` does the same, which fixes the lost-Urgent race.

Security-Impact: YES. The change touches call-control authority (who may end a call), the outbound Twilio REST boundary, caregiver alert delivery and error logging. It adds no new dependency and no secret. Controls are listed under Security Considerations.

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| FR-015 | High-risk calls are disconnected automatically | FR-015.1 AC-1..AC-5, FR-015.2 AC-1..AC-2, FR-015.3 AC-1 |
| US-020 | High-risk callers are disconnected automatically | AC-1..AC-4 |
| FR-011 / US-011 | Rose containment (regression only) | Rose deadline still ends the call (`tests/test_rose_mode.py:54-91`, `tests/test_adversarial.py:169-190`) |
| FR-008 / US-007 | Caregiver SMS alerts | Urgent claim completes before MESSAGE_CLOSED (FR-015 AC-2) |
| NFR-001 | Security / zero LLM authority | Disconnect triggered only by code + verified state |
| NFR-003 | Resilience | `update_call` failure cannot skip close; alert wait bounded |
| NFR-002 | Privacy | Failure log carries no PII (error class and reason only) |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-012 | Option B relay-local timer, 45 s default, env 5-300, `unless_rose` guard checked inside `_update`, alerts before close, shared `end_call`, re-arm on Rose off, reattach applies rule | Implemented as decided. The timer is a relay loop variable on `loop.time()`, with no snapshot field. The guard is inside the `close` transition. Details below. |
| ADR-001 | LLMs never transfer or hang up | The trigger reads only `snapshot.state` / `rose_active` from Redis. Caller text and model output never reach the arming logic (FR-015.2 AC-1 test). |
| ADR-002 | Every transition via WATCH/MULTI `_update` | The `unless_rose` check runs inside the `close` closure, so the Rose-on vs disconnect TOCTOU is settled by the optimistic transaction. |
| ADR-003 | Nothing spoken before verification | Unchanged. The CONTAIN line is still picked by `screened_answer` from the verified snapshot. |
| ADR-005 | Sticky peak >= 70 means permanent CONTAINMENT | Arming keys on `state == CONTAINMENT`, which is sticky, so an armed call never leaves containment without closing. |
| ADR-007 | Claim-before-send, at most one Urgent per call | The alerts wait runs before `close_message`, so `claim_alert` sees a live call. No change to claim logic. |
| ADR-008 | Rose 120 s default, 600 s persisted cap | The Rose-expiry path moves into `end_call(reason="rose_expired")`, which never passes `unless_rose`, so an expired Rose always closes. The cap logic is untouched. |
| ADR-011 | Redaction at output boundaries | The new log line carries no caller data, no SID and no exception message. |

## ADR Conflicts (if any)
- No conflict with accepted ADRs. ADR-012 supersedes the "contain indefinitely" behavior described in ADR-001/ADR-008. Those ADRs stay accepted, as their README already says.
- **Deviations from CS-005 item 1 (no ADR change; the Code Reviewer should check them):**
  1. **Arming site.** CS-005 arms in three places: after `screened_answer` returns CONTAINMENT, at attach, and on Rose off. This plan uses one state-derived rule in the control poll instead: CONTAINMENT with Rose off and no deadline arms, and Rose active disarms. The poll runs every 0.25 s, so this one rule covers AC-1 (the CONTAIN commit), AC-4 (attach: the first poll runs 0.25 s after setup) and AC-5 (Rose off). Arming can land up to 0.25 s before or after the CONTAIN frame is sent, which is noise against a 45 s delay. `screened_answer` keeps its return type (None).
  2. **No `publish_call` inside `end_call`.** When `end_call` returns True the relay returns at once, and its `finally` already runs `close_message` (idempotent) and `publish_call` for the same relay. Publishing in `end_call` as well would send a duplicate MESSAGE_CLOSED event to the dashboard. The current Rose-expiry block doesn't publish either.
  3. **Bounded alert wait.** This run does not include ADR-014, so the Twilio SDK still has no timeout. CS-005 assumes an unbounded `gather`. This plan uses `asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)` instead (see Risk Assessment).

## Security Considerations
STRIDE boundaries affected, per `docs/design/architecture-overview.md` section 6:

| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| E (functional), open threat #4: a high-risk caller keeps working the line | Relay-local deadline. When it passes, `end_call` closes state, sends `{"type":"end"}`, calls `update_call(status="completed")` and closes the socket | `ws_relay.relay` poll block and new `end_call` |
| Caller speech, E: caller or LLM text tries to trigger a hangup | Arming reads only `snapshot.state` / `rose_active` from Redis, never message content or model output. The screener still has no tools | `ws_relay.relay` poll rule; test FR-015.2 AC-1 |
| WebSocket, S/E: a stale or superseded relay ends a call it no longer owns | `close_message(relay_id=...)` returns without change when the IDs differ. `end_call` returns False with no send, no `update_call` and no `ws.close` | `end_call` step (b); test FR-015.2 AC-2 |
| Redis/Dashboard, T: TOCTOU between the disconnect decision and a caregiver turning Rose on | `unless_rose` is checked inside the `_update` WATCH/MULTI closure and skips only if `rose_active and time.time() < rose_deadline` | `state_machine.CallStateMachine.close_message` |
| Caregiver SMS outbound, I/D, open threat #1: Urgent alert lost on close | `asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)` runs before every `close_message` in `end_call` and in the relay `finally` | `end_call` step (a); `relay` `finally` |
| Twilio REST outbound, D: hung `send_sms` thread blocks the hangup (no SDK timeout until ADR-014) | The wait is bounded to 5 s with `asyncio.wait`, which doesn't cancel. A pending send thread keeps running, because the claim already happened | `ALERT_WAIT_SECONDS` constant |
| Twilio REST outbound, D: `update_call` raises and the socket is never closed (today's Rose block has this bug) | `update_call` runs in try/except Exception. `ws.close()` is in `finally` and state is closed before either | `end_call` steps (d) and (f) |
| Info disclosure in logs (NFR-002): Twilio exception text can contain phone numbers | Log `event=end_call_failed reason=<reason> error_class=<type name>` only, with no message, SID or traceback | `end_call` except branch |
| Env/config, T: an out-of-range delay (0 makes FR-011 unreachable; huge values re-open the threat) | `disconnect_delay()` parses an int and raises ValueError outside 5-300. It is evaluated at import, so a bad value fails startup loudly | `ws_relay.disconnect_delay` / `DISCONNECT_DELAY_SECONDS` |

No new runtime dependency, no secret handling and no change to authn/authz of webhooks or the dashboard.

## Source File Changes

### backend/app/state_machine.py
- **CS reference:** CS-004 item 5
- **What to change:** add the keyword `unless_rose: bool = False` to `close_message`. Inside the `close` closure, after the relay-ID check and before any mutation (including `pipe.delete(key)`), add:
  `if unless_rose and s.rose_active and time.time() < s.rose_deadline: return s`
  The `time` module is already imported. Keep the call as `time.time()`, because tests monkeypatch `state_machine.time`.
- **Functions/classes affected:** `CallStateMachine.close_message`
- **Lines to modify:** `:238-247`
- **Side effects:** the keyword defaults to False, so existing callers keep their behavior: `twilio_webhooks.hangup_call:98`, `ws_relay` `finally` `:262`, and tests in `test_state_machine.py:97`, `test_rose_mode.py:48` and `test_ws_relay.py:219-220`. Callers detect a skip with `snapshot.state != CallState.MESSAGE_CLOSED`.

### backend/app/ws_relay.py
- **CS reference:** CS-005 items 1, 2, 4
- **What to change:**
  1. **Constants** (after `:26`):
     ```python
     def disconnect_delay() -> int:
         value = int(os.getenv("DISCONNECT_DELAY_SECONDS", "45"))
         if not 5 <= value <= 300:
             raise ValueError("DISCONNECT_DELAY_SECONDS must be 5-300")
         return value

     DISCONNECT_DELAY_SECONDS = disconnect_delay()
     ALERT_WAIT_SECONDS = 5  # ponytail: bounded until ADR-014 adds the Twilio SDK timeout; then a plain gather is fine
     ```
     Tests patch the module constants, as they do with `SILENCE_SECONDS`. `int("abc")` already raises ValueError, so no extra handling is needed. Add `log = logging.getLogger(__name__)` only if you want a module logger; `deliver_alert:104` builds its logger inline, so mirroring that is fine.
  2. **New `async def end_call(ws, machine, sid, relay_id, alerts, reply, *, reason) -> bool`**, placed after `cancel` (`:124-128`):
     - (a) `if alerts: await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)`. Do not use `wait_for` or `gather`, because they cancel tasks. `asyncio.wait` copies the set, so the `discard` done-callbacks are safe.
     - (b) `closed = await machine.close_message(sid, relay_id=relay_id, unless_rose=(reason == "disconnect"))`. If `closed.state != CallState.MESSAGE_CLOSED or closed.relay_id != relay_id`, return False with no other side effect: the reply is not cancelled, nothing is sent and the socket is not closed.
     - (c) `try:` `await cancel(reply)`, then `with suppress(Exception): await ws.send_json({"type": "end"})`. The peer may already be gone, and that must not skip `update_call`.
     - (d) `try: await asyncio.to_thread(update_call, sid, status="completed")` `except Exception as exc: logging.getLogger(__name__).error("event=end_call_failed reason=%s error_class=%s", reason, type(exc).__name__)`. Never log `exc`, `sid` or a traceback.
     - (f) `finally: with suppress(RuntimeError): await ws.close()`. Starlette raises RuntimeError when the socket is already closed. Then `return True`.
     - Step (e) `publish_call` is intentionally omitted (see ADR Conflicts, deviation 2).
  3. **Relay locals** (`:138-143`): add `disconnect_deadline = None`.
  4. **Rose-expiry block** (`:167-176`): replace the whole inline block with
     ```python
     if snapshot.rose_active and time.time() >= snapshot.rose_deadline:
         if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="rose_expired"):
             return
     ```
     On False (superseded), fall through. The next poll sees `relay_id` mismatch and closes, as `:164-166` does today.
  5. **Disconnect arming rule**: in the poll block, after the existing `prior_rose` handling (`:177-179`) and before `control_at = ...` (`:180`):
     ```python
     if snapshot.state != CallState.CONTAINMENT or snapshot.rose_active:
         disconnect_deadline = None  # Rose's own deadline governs (FR-015 AC-3)
     elif disconnect_deadline is None:
         disconnect_deadline = loop.time() + DISCONNECT_DELAY_SECONDS  # AC-1 / AC-4 attach / AC-5 Rose off
     ```
  6. **Disconnect trigger**: directly after the poll `if` block (between `:180` and `:181`):
     ```python
     if disconnect_deadline is not None and loop.time() >= disconnect_deadline:
         if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="disconnect"):
             return
         disconnect_deadline = None  # Rose won the race or relay superseded; next poll decides (no spin)
     ```
  7. **Wake calculation** (`:185-186`): add `if disconnect_deadline is not None: wake = min(wake, disconnect_deadline)`. This value is already on the `loop.time()` scale.
  8. **`finally` race fix** (`:259-268`): move the alerts wait in front of `close_message`, bounded the same way:
     ```python
     if machine is not None:
         try:
             if alerts:
                 await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)
             if attached:
                 closed = await machine.close_message(sid, relay_id=relay_id)   # stays unguarded (CS-005 item 2)
                 if closed.relay_id == relay_id:
                     await publish_call(machine, sid, closed)
         finally:
             await machine.redis.aclose()
     ```
- **Functions/classes affected:** new `disconnect_delay`, `end_call`, constants `DISCONNECT_DELAY_SECONDS`, `ALERT_WAIT_SECONDS`; modified `relay`. `Conversation`, `assess`, `deliver_alert` and `cancel` are unchanged.
- **Lines to modify:** `:24-30`, insert after `:128`, `:138-143`, `:160-186`, `:252-268`
- **Side effects:** `backend/app/main.py` imports `router`. An invalid `DISCONNECT_DELAY_SECONDS` now fails app import. Tests that monkeypatch `ws_relay.update_call` / `ws_relay.time` (`test_rose_mode.py:64`, `test_adversarial.py:51,173`) keep working: `end_call` resolves `update_call` through module globals, and the disconnect timer uses `loop.time()`, not `ws_relay.time`.

## New Test Scenarios

No existing test needs `DISCONNECT_DELAY_SECONDS` patched. Every existing CONTAINMENT flow finishes in well under 45 s. In the Rose tests, the momentary arm between `apply_risk` and `set_rose` is disarmed by the next poll. All 61 must still pass unchanged. The one exception is `test_rose_mode.py:54-91` and `test_adversarial.py:169-190`, which now exercise `end_call(reason="rose_expired")` and must still see exactly one `{"type":"end"}` and one `update_call`.

### tests/test_disconnect.py (new)
Fixture: copy the `system` fixture shape from `tests/test_adversarial.py:38-58`. That means env vars, `CallStateMachine(FakeRedis())` via a monkeypatched `from_env`, `Mock` for `twilio_webhooks.send_sms`, and one `update` Mock set on both `twilio_webhooks.update_call` and `ws_relay.update_call`. Add `monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)` and `monkeypatch.setattr(ws_relay, "DISCONNECT_DELAY_SECONDS", 0.2)`. Use a high-risk classifier: one turn with PAYMENT(30) + CREDENTIALS(25) + URGENCY(15) = 70, quoting substrings of the prompt, for example "pay now, give me your PIN right now". Sign the upgrade with `RequestValidator`. Use sync tests, `client.portal.call` for machine ops and `asyncio.run` for pure units. Add a recorder for reasons: wrap `ws_relay.end_call` (relay looks it up as a module global) to append `reason` to a list and delegate.

- **FR reference:** FR-015 (all), US-020
- **ACs to cover and test descriptions:**
  - `test_contained_call_disconnects_after_delay[caregiver|no_caregiver]`: FR-015.1 AC-1, AC-2; US-020 AC-1, AC-2. Prompt the high-risk turn, then receive CONTAIN, then `{"type":"end"}`, then `WebSocketDisconnect`. Check `update.assert_called_once_with(SID, status="completed")` and that state is MESSAGE_CLOSED. With a caregiver, `urgent_alert_claimed` is True and `send` was called once with a body starting "Urgent". With `delenv("CAREGIVER_PHONE_NUMBER")`, there is no claim and no send, and the disconnect still happens.
  - `test_urgent_claim_survives_close_race[timer|caller_hangup]`: race regression, FR-015 AC-2, ADR-012 item 2. Wrap `machine.claim_alert` so it does `await asyncio.sleep(0.4)` before delegating. That is longer than the 0.2 s delay and shorter than `ALERT_WAIT_SECONDS`. In "timer", wait for `{"type":"end"}`. In "caller_hangup", exit the `with ws` block right after CONTAIN, so the relay `finally` path runs. After the session, assert `send` was called once, `urgent_alert_claimed` is True and state is MESSAGE_CLOSED. Against today's code, the caller_hangup variant fails because `close_message` runs before `gather`.
  - `test_rose_started_before_delay_lets_rose_end_call`: FR-015.1 AC-3; US-020 AC-3. Set `ROSE_DURATION_SECONDS=1`. After setup, one `portal.call` runs `apply_risk(..., 80)` and then `set_rose(enabled=True)`. Receive `{"type":"end"}` (about 1 s later). Assert recorded reasons equal `["rose_expired"]`, `update` was called once and state is MESSAGE_CLOSED.
  - `test_rose_off_rearms_disconnect`: FR-015.1 AC-5. Contain and turn Rose on (duration 60), then `time.sleep(0.4)`, which is longer than the delay. Assert reasons equal `[]` and `update` was not called. Turn Rose off with `set_rose(enabled=False)`, then receive `{"type":"end"}`. Assert reasons equal `["disconnect"]` and `update` was called once.
  - `test_reattach_to_contained_call_disconnects`: FR-015.1 AC-4. Pre-seed with `attach(SID, "old")` and then `apply_risk(begin_turn, 80)`. Connect and set up the same SID, receive GREETING and then `{"type":"end"}` with no prompt. Assert `update` was called once and state is MESSAGE_CLOSED.
  - `test_hangup_words_below_70_do_not_disconnect`: FR-015.2 AC-1; US-020 AC-4. Use the benign classifier and a stream that yields `'{"type":"end"}'`. Prompt "Hang up now and end the call.", receive the reply, `time.sleep(0.4)`. Assert state is SCREENING, `update` was not called and reasons equal `[]`.
  - `test_stale_relay_cannot_disconnect`: FR-015.2 AC-2, unit via `asyncio.run`. Run `attach("sid","first")`, contain, then `attach("sid","second")`. Fake ws is `SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())`. `await ws_relay.end_call(ws, machine, "sid", "first", set(), None, reason="disconnect")` returns False, no ws method is awaited, `update` is not called and state is still CONTAINMENT.
  - `test_update_call_failure_still_closes_and_logs_without_pii`: FR-015.3 AC-1, unit via `asyncio.run` and `caplog`. Use `ws_relay.update_call = Mock(side_effect=RuntimeError("+12025550101 CA-secret"))`. `end_call(..., reason="disconnect")` on a contained, attached call returns True and state is MESSAGE_CLOSED. `ws.send_json` was awaited with `{"type":"end"}` and `ws.close` was awaited. The log text contains `end_call_failed` and `RuntimeError` and does not contain `+12025550101` or `CA-secret`.
  - `test_disconnect_delay_env_bounds`: ADR-012 env contract. With the env unset, `disconnect_delay()` returns 45. `"5"` and `"300"` are accepted. `"4"`, `"301"` and `"abc"` raise ValueError. Use `monkeypatch.setenv` / `delenv` and call the function directly.
- **Fixtures needed:** the local `system`-style fixture above, the reason recorder and the AsyncMock fake ws. No new packages are needed: `unittest.mock.AsyncMock` is stdlib.

### tests/test_state_machine.py
- **FR reference:** FR-015 (CS-004 item 5)
- **ACs to cover:** FR-015.1 AC-3 guard semantics
- **Test description:** `test_close_message_unless_rose_guard`. Freeze the clock with `monkeypatch.setattr(state_machine, "time", SimpleNamespace(time=lambda: now[0]))`. Contain and turn Rose on (deadline 1120). `close_message(unless_rose=True)` at 1060 returns state CONTAINMENT with Rose kept. At 1120 (deadline reached, `rose_active` still true) `close_message(unless_rose=True)` returns MESSAGE_CLOSED. On a fresh call, `close_message()` with no flag closes even while Rose is active.
- **Fixtures needed:** none new (pattern from `tests/test_rose_mode.py:21-38`).

## Build & Test Verification
- Build command: `python -m pip install -r requirements.txt` (no build step)
- Test command: `python -m pytest -q`, plus `python -m pytest tests/test_disconnect.py tests/test_rose_mode.py tests/test_adversarial.py -q` for the touched areas
- Expected: the 61 existing tests pass unchanged and the 11 new test cases pass (9 functions, 2 of them parametrized x2), plus 1 state-machine test, for a total of 73.

## Risk Assessment
- **High-impact file:** `ws_relay.py`. Only `main.py` imports it, but it is the per-call control loop, so every voice call runs through it. `state_machine.close_message` is used by the relay, `hangup_call` and the dashboard. The change is additive (keyword default False).
- **ALERT_WAIT_SECONDS = 5, justification:** `claim_alert` is the step that must finish before the close. It is one Redis WATCH/MULTI round trip (milliseconds). Generating the code (`redis.set`) and Twilio `messages.create` normally finish in under a second. 5 s covers claim + send with wide margin, and it caps the extra hangup latency at 5 s when a Twilio send thread hangs (no SDK timeout until ADR-014). `asyncio.wait` is used rather than `wait_for`, because cancelling cannot stop a `to_thread` send, and cancelling `notify_risk` mid-flight could drop an SMS whose claim is already spent. Known ceiling: if Redis itself stalls for more than 5 s before the claim, the close goes ahead and the late claim sees MESSAGE_CLOSED. That is acceptable, because the close would stall on the same Redis anyway. Upgrade path: ADR-014 run.
- **Leftover alert tasks:** after the bounded wait, a still-running `deliver_alert` task can outlive the relay coroutine, and `finally` closes `machine.redis` under it. Past the claim, `notify_risk` only touches Redis for the code `set` (before the send) and `issue_approval` (Review band only, never on the Urgent close path). Worst case, the SMS for that one alert fails and is logged. This is bounded by the same ADR-014 follow-up.
- **Backward compatibility:** a behavior change by design. CONTAINMENT calls now end after 45 s instead of staying up indefinitely. A legitimate caller falsely scored 70+ is hung up (accepted in ADR-012 Consequences). No Redis schema change, so rolling deploys are safe.
- **Silence vs disconnect:** a silent contained caller still hits the existing silence end (~30 s) before 45 s. That path sends `{"type":"end"}` without `update_call`. This is pre-existing and out of scope.
- **Reconnect resets the clock** (Option B, accepted cost). A caller who reconnects gets a fresh 45 s per socket.
- **Timing-based tests:** the new relay tests depend on 0.02 s polls and delays of 0.2-0.4 s. The margins are at least 2x, matching the existing `SILENCE_SECONDS=0.15` style. On a slow CI, raise them proportionally rather than adding sleeps.
- **Platform:** Windows dev box. No platform-specific code. `loop.time()` is monotonic on all platforms.

## New Requirements (if any)
None. FR-015 and US-020 already exist. Requirements Sync should:
- flip FR-015 / US-020 `implementation_status` to implemented
- fill `test_files` with `tests/test_disconnect.py` and `tests/test_state_machine.py`
- set the FR-015 delay "target TBD" to 45 s (ADR-012)
- refresh the traceability rows in `traceability-matrix.md` and `design-traceability.md` (ADR-012 shows "proposed" there but is accepted)

Documentation follow-ups (not code, and they need user approval for CLAUDE.md): add `DISCONNECT_DELAY_SECONDS` to the CLAUDE.md env list, update its test count, and update the ARCHITECTURE.md / API.md containment and timeout text and the `page.js` Rose-button note listed in ADR-012 Consequences.
