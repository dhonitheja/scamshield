---
id: "CS-005"
title: "ws_relay and personas: per-call ConversationRelay loop"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/ws_relay.py", "backend/app/personas.py"]
satisfies_fr: ["FR-002", "FR-003", "FR-006", "FR-008", "FR-011", "FR-015"]
satisfies_nfr: ["NFR-002", "NFR-003", "NFR-004", "NFR-005", "NFR-006"]
constrained_by_adrs: ["ADR-001", "ADR-003", "ADR-008", "ADR-011", "ADR-012", "ADR-014", "ADR-015", "ADR-016", "ADR-017"]
---

# CS-005: ws_relay (and personas)

## Description
One `relay` coroutine per accepted socket (`ws_relay.py:131-268`). It owns one reader task and at most one reply task, one assessment task and a set of alert tasks. The screener LLM has no tools and no call authority (ADR-001). `personas.py` holds `GREETING`, `SCREENER_PROMPT`, `ROSE_PROMPT` constants only.

## Public Interface
- `router` with `@router.websocket("/ws/relay") async relay(ws)` (`:131-132`). Rejects an invalid signature with 1008 before `accept` (`:133-135`); closes 1008 if no `setup` with `callSid` arrives within `SILENCE_SECONDS=15` (`:145-148`).
- Constants: `SILENCE_SECONDS=15`, `RESPONSE_SECONDS=12`, `CONTROL_POLL_SECONDS=0.25` (`:24-26`); fixed lines `REPROMPT, FALLBACK, CLARIFY, CONTAIN` (`:27-30`).
- `async stream_reply(history, *, system=SCREENER_PROMPT) -> AsyncIterator[str]` (`:34-46`): `AsyncAnthropic(max_retries=0).messages.stream(max_tokens=120)`, history starts at the first user turn (`:36`).
- `class Conversation` (`:49`): `history`, `playback`; `begin_speech()`, `interrupt(spoken)`, `speak(ws, token, last)`, `answer(ws, context, *, rose=False)` (12 s timeout, fallback on provider error), `screened_answer(ws, context, assessment)` (`:85`).
- `async assess(machine, sid, turn_id, turns, alerts) -> CallSnapshot | None` (`:107`): classify, verify, `apply_classification`, `publish_call`, spawn `deliver_alert`; any exception returns `None`.
- `async deliver_alert(machine, sid, snapshot, signals)` (`:100`); `async cancel(task)` (`:124`).

## Invariants
- `screened_answer` awaits `asyncio.shield(assessment)` and picks the reply from the verified state: `None` gives FALLBACK; `rose_active` gives the Rose stream; CONTAINMENT gives CONTAIN; REVIEW gives CLARIFY; otherwise the screener stream (`:85-97`). Nothing is spoken before verification (ADR-003).
- A reconnect (`attach` with new `relay_id`) supersedes the old socket: the poll sees `snapshot.relay_id != relay_id` and closes (`:163-166`).
- Silence: one REPROMPT, then `{"type":"end"}` (`:237-245`).
- Rose deadline is read from persisted state and also bounds the wake time (`:161`, `:167-176`, `:185-186`).
- Only redacted text is stored: `clean = redact(prompt)` (`:268`) feeds `caller_turns`, the transcript event and LLM history (NFR-002.6, PLAN-002).

## Internal Data Structures
`Conversation.history: list[{"role","content"}]`, `caller_turns: dict[int,str]`, `alerts: set[Task]`, per-socket `relay_id = uuid4().hex`.

## Key Algorithms
Single-threaded event loop using `asyncio.wait` over reader and reply tasks with a computed wake time (poll, silence deadline, Rose deadline). Barge-in cancels the reply and trims history to the spoken prefix.

## Component Interactions
CS-001/002 (signature), CS-003 (`classify_turn`, `verify`), CS-004 (all transitions), CS-006 (`notify_risk`, `update_call`), CS-007 (`publish_call`; after the events.py move, imported from `events`). Dependency direction is downward only.

## Planned changes (with insertion points)
1. **FR-015 `end_call` helper and disconnect (ADR-012 accepted, Option B; implemented in PLAN-001).**
   - New module-level `async def end_call(ws, machine, sid, relay_id, alerts, reply, *, reason) -> bool`, where `reply` is the relay's current reply task (or `None`; end_call owns cancelling it, call sites do not), `alerts` is the relay's `set[asyncio.Task]` of in-flight `deliver_alert` tasks and `reason` is `"disconnect"` (FR-015 timer) or `"rose_expired"`: (a) `await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)` first (ALERT_WAIT_SECONDS=5) so an in-flight Urgent claim completes (fixes the former race, see 4; bounded so a hung SMS send cannot delay the end; the 4 s SDK timeout of ADR-014 ends the abandoned thread); (b) `closed = await machine.close_message(sid, relay_id=relay_id, unless_rose=(reason == "disconnect"))`. The guard (CS-004 item 5) skips only when Rose is active AND `time.time() < rose_deadline`; a `rose_expired` call always closes. If `closed.state != MESSAGE_CLOSED` (Rose skip) or `closed.relay_id != relay_id` (superseded), return `False` immediately with no side effects (the reply is not cancelled) and no `ws.close()`; (c) after a successful close, cancel the reply (exceptions from an already-failed reply suppressed), then `ws.send_json({"type":"end"})` in try; (d) `await twilio_call(update_call, sid, status="completed", attempts=2)` (PLAN-004; `update_call` is passed by module global so tests can patch `ws_relay.update_call`) inside `try/except Exception` that logs `event=end_call_failed, error_class` and never skips the socket close (FR-015.3, NFR-003.6); (e) no `publish_call` here: on a `True` return the relay `finally` re-runs `close_message` for the same relay and publishes the single closing snapshot; (f) `await ws.close()` in a `finally` that covers only steps (c)-(d) and then returns `True`, so every path that actually closed the call also closes the socket, and the skip or superseded return in (b) never does. Failure logs include `reason`. **Return contract:** `True` means the call was closed here and the socket closed, so the caller must `return` from the relay loop (as `:176` does today); `False` means skipped for Rose or superseded, so the loop continues and the caller must disarm (see Disarming). The close and send order matches the current Rose expiry block.
   - Replace the inline Rose-expiry block at `:167-176` with `if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="rose_expired"): return` (on `False`, fall through to the loop, as the superseded-relay branch of the current block does after `close_message`; it currently skips `ws.close` if `update_call` raises).
   - The disconnect trigger calls `if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="disconnect"): return`. On `False` the loop continues and the deadline is disarmed (below).
   - Trigger (single poll-based rule, as shipped): on every control poll, if the persisted state is not CONTAINMENT or Rose is active, set `disconnect_deadline = None`; otherwise, if no deadline is set, arm `disconnect_deadline = loop.time() + DISCONNECT_DELAY_SECONDS` (env, default 45, valid 5-300; Option B chosen at Design sign-off 2026-12-11). This one rule covers the transition into CONTAINMENT (AC-1), reattach to an already-contained call (first poll after attach, AC-4) and Rose going off (fresh delay, AC-5). The deadline joins the wake calculation; once it passes, the disconnect trigger runs right after the poll block. (Option A, persisted `disconnect_at`, was rejected; CS-004 item 6 and CS-007 item 4 do not apply.)
   - **Disarming.** `disconnect_deadline = None` whenever the poll sees Rose active and immediately after any `False` return from `end_call`; a `None` deadline contributes nothing to the wake calculation, so a skipped end can never leave an expired deadline that spins the loop. The next poll re-arms a fresh delay if the call is still contained with Rose off.
   - `close_message` also guarded by `relay_id`, so a stale relay cannot end a call it no longer owns (FR-015.2 AC-2).
2. **`close_message` `rose` guard.** Uses the new `unless_rose` flag of CS-004; the final `close_message` in `finally` (`:262`) stays unguarded.
3. **NFR-002 redact at `:268` (ADR-015; implemented in PLAN-002).** `caller_turns[turn_id] = redact(prompt)`; compute `clean = redact(prompt)` once and reused for the `publish_call` transcript (`:271`) and `session.history.append` (`:273`).
4. **Alert race fix.** In `finally` reorder: `if alerts: await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)` before `machine.close_message` (shipped in PLAN-001). Required by FR-015 AC-2. The bound is interim: `send_sms` runs in a thread that cannot be cancelled, so a hung send is abandoned after 5 s; the ADR-014 SDK timeout (4 s per connect/read, CS-006 change 2, PLAN-004) guarantees the thread ends, and `ALERT_WAIT_SECONDS` stays the hard bound on close latency.
5. **NFR-004 bounds (ADR-016; implemented, PLAN-005).** As built: constants `MAX_PROMPT_CHARS = 1000`, `MAX_CALLER_TURNS = 20`, `MAX_HISTORY_MESSAGES = 40`; `clean = clean_prompt(prompt)`: `clean_prompt` pre-slices to 2000 chars, drops the token the slice cuts (a prompt with no whitespace past 2000 chars becomes empty), collapses whitespace (PLAN-008: so a digit group split by a double space, tab or newline is one run for `redact`; stored turns are whitespace-normalized), redacts, then truncates to 1000; `caller_turns` pruned by lowest id; `Conversation.trim()` runs on the prompt path after cancelling the reply and trims only when above `MAX_HISTORY_MESSAGES`, then restores a user turn first; the interrupt prefix is capped at `MAX_PROMPT_CHARS`; the `finally` close/publish block runs under `suppress(RedisError)` (a contended or failed teardown is reconciled by `/twilio/status` and the state TTL) and `await machine.aclose()` (no-op on the shared client); `StateContention` is a `RedisError`, so it reaches the existing close-1011 path, and in `assess` it yields `None` and the FALLBACK. Known gaps: head-truncation lets a caller push a cue past 1000 chars in one utterance (accepted; no authority granted); frame size relies on uvicorn's 16 MiB `--ws-max-size`. Original plan text: Cap `caller_turns` and `history` (prune oldest; never drop the latest key, since `verify` requires it to be the max; history keeps a user turn first and never the in-flight `playback` entry). Truncate `prompt` to 1000 chars before storing. Replace `CallStateMachine.from_env()` (`:150`) usage and `machine.redis.aclose()` (`:268`) with `machine.aclose()`. Catch `StateContention` and close 1011.
6. **NFR-003.7 (ADR-014; implemented, PLAN-004).** `deliver_alert` logs `event=alert_failed error_class=...` only. The `release_alert(sid, band)` call (CS-004 item 7) lives in `notify_risk` (CS-006 change 3), not in `deliver_alert`, because only `notify_risk` knows the band; `deliver_alert` just sees the re-raised error. A later assessed turn then retries.
7. **NFR-006 (ADR-017; implemented, PLAN-006).** As built: `relay` logs `signature_rejected channel=ws` on the reject branch and `call_attached` after setup; `end_call` logs `call_closed reason=disconnect|rose_expired`; the relay `finally` logs `call_closed reason=relay_exit` only if `end_call` has not already ended the call; `assess` logs `assessment_failed error_class=` (no exception message). All events carry `call_ref` only. Original plan: Replace `logging.getLogger(__name__).error("Caregiver SMS ...")` with the JSON logger; add events `relay_attached`, `relay_closed`, `classifier_failed` (in `assess`'s `except`, `:119`), `signature_rejected`.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-002 | `ws_relay.py:131-148`, `:237-245` |
| FR-003 | `:85-97`, `:107-121` |
| FR-006 reconnect | `:150-151`, `:163-166` |
| FR-011 Rose in loop | `:161-186` |
| FR-015 (implemented, PLAN-001) | items 1, 2, 4 |
| NFR-002.6 (implemented, PLAN-002) | item 3 |
| NFR-003 | `:24-26`, `:70-83` |
| NFR-004 items 6-8 (implemented, PLAN-005) | item 5; `tests/test_resource_bounds.py` |
| NFR-005 | `:34-46`, `:70-83` |
