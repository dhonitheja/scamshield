---
id: "PLAN-003"
title: "FR-014 status callback closes call state; events.py extraction"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement FR-014 / US-018 per ADR-013: signed POST /twilio/status closes state on terminal CallStatus (unknown SID -> 204, no state; non-terminal ignored; idempotent; exactly one closing dashboard event), and move STREAM/publish_call into backend/app/events.py with dashboard_api re-exports."
addresses_fr: ["FR-014", "FR-012", "FR-006"]
addresses_nfr: ["NFR-001", "NFR-003"]
addresses_us: ["US-018"]
constrained_by_adrs: ["ADR-001", "ADR-002", "ADR-006", "ADR-009", "ADR-010", "ADR-011", "ADR-012", "ADR-013", "ADR-016"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-003: FR-014 status callback closes call state; events.py extraction

## Summary
`POST /twilio/status` stays behind `require_twilio_form`. On a terminal `CallStatus` it closes the call through `close_message(sid, external=True)`, which runs in the existing `_update` WATCH/MULTI transaction. It publishes one closing dashboard event only when that transaction actually changed the state, and it always returns 204. `STREAM` and `publish_call` move to a new `backend/app/events.py`, so `twilio_webhooks` can publish without importing `dashboard_api`, which would create an import cycle.

Security-Impact: YES. No new boundary, but an existing boundary changes. The "Twilio HTTP webhooks" boundary in architecture-overview §6 gains a state-mutating endpoint: `/status` goes from a no-op to a writer that can close any known call. The controls are the HMAC signature (ADR-010), an exact allowlist of terminal statuses, no state creation for an unknown SID, idempotency, and no caller- or LLM-derived data. ADR-001 is unchanged: the callback only closes and never transfers or chooses a destination.

### Design decision: changed flag from inside the transaction (not snapshot-first)
CS-006 change 1 and CS-004 item 8 sketch `before = snapshot(); close_message(); publish if before != CLOSED`. That is a TOCTOU race. The snapshot and the close are two transactions, and the relay's `finally` can close and publish between them, which gives two closing events. This plan decides inside the same WATCH transaction instead. A new keyword `close_message(..., external=True)` behaves as follows:
- If the state is already `MESSAGE_CLOSED`, it returns `None` and mutates nothing. Whoever closed the call first owns the event.
- Otherwise it closes the call as today and also sets `relay_id = None` (detach). A live relay then sees `snapshot.relay_id != relay_id` (or `MESSAGE_CLOSED`) on its next control poll, exits, and its `finally` `close_message(sid, relay_id=relay_id)` hits the relay-mismatch early return, so `closed.relay_id == relay_id` is false and it does **not** publish a second event.

Single publish holds in every ordering:
| Ordering | Who publishes |
|----------|---------------|
| Callback, no relay ever attached / relay long gone | callback (state changed) |
| Callback first, relay still attached (caller hung up) | callback; relay finally skips (detached) |
| Relay finally first, then callback | relay finally; callback sees CLOSED and returns `None` |
| Run-1 `end_call` (disconnect / rose_expired) -> `update_call(completed)` -> callback | relay finally (relay_id intact because `end_call` passes its own relay_id); callback no-op |
| `hangup_call` (SMS/dashboard) -> `update_call(completed)` -> callback | relay finally (as today); callback no-op |
| Transfer (`APPROVED_TRANSFER`), relay finally then Dial leg ends -> callback | relay finally; callback no-op |

Default `external=False` keeps every existing caller and test unchanged.

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| FR-014 | Twilio call status callback reconciles call state | FR-014.1 AC-1 (regression), FR-014.2 AC-1, AC-2, AC-3, FR-014.3 AC-1, AC-2 |
| US-018 | Reconcile call state from Twilio status callbacks | AC-1 |
| FR-012 | Dashboard API / SSE | Regression: `dashboard_api.STREAM`, `publish_call` and `stream_events` keep resolving; one closing event per call |
| FR-006 | Call state | Regression: `close_message` default semantics unchanged; closed is terminal |
| NFR-001 | Security | Signed-only callback (403 unsigned/tampered) |
| NFR-003 | Resilience | Ghost calls reconciled without a relay (ADR-013 satisfies NFR-003) |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-013 | Terminal status -> `close_message(sid)` without relay_id via `_update`; unknown SID 204 with no state; idempotent; `events.py` with re-exports; publish only when state changed | Implemented as decided. "Changed" is computed inside the transaction (see Design decision), which is the race-free way to do the before/after comparison the ADR calls for. |
| ADR-001 | LLMs and untrusted input never control calls | Callback input is Twilio-signed and can only close. No transfer or destination path. |
| ADR-002 | All transitions via WATCH/MULTI `_update` | `external` lives inside the existing `close` transition. No new Redis path. |
| ADR-006 | Single-use hashed approvals | Close deletes the approval digest key (`pipe.delete(key)`), so outstanding tokens fail (FR-014.2 AC-2). |
| ADR-009 | Dashboard via Redis stream + SSE | `publish_call` is moved byte-for-byte. Same stream name, `maxlen=2000`. |
| ADR-010 | Signatures over `PUBLIC_BASE_URL` | The router-level `require_twilio_form` is untouched and already covers `/status`. |
| ADR-011 | Redact at output boundaries | `publish_call` keeps its `redact()` calls. A closing event carries no text anyway. |
| ADR-012 | Relay-owned disconnect timer, Rose-aware | No change to `ws_relay` control logic. A terminal callback ends a contained or Rose call because the phone call is physically over. The relay's poll exits before its disconnect or Rose checks run, and `update_call` is not called for an already-ended call. |
| ADR-016 | Resource bounds / shared client (later run) | Keep `CallStateMachine.from_env()` per request and close the client in `finally`, as `/sms` does. Create it only on the terminal path, so non-terminal callbacks never touch Redis. |

## ADR Conflicts (if any)
None with accepted ADRs. Design-doc deviation (not an ADR): CS-004 item 8 says "No signature change" and CS-006 change 1 prescribes snapshot-first. This plan adds the keyword `external` to `close_message` and uses the in-transaction flag instead. Resolution: Requirements Sync updates CS-004 item 8 and CS-006 change 1 to match (Step 7).

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| Spoofed or forged callback closes a live screening call (S/T/D) | Router dependency `require_twilio_form` (HMAC over `PUBLIC_BASE_URL` + path + query + fields). Unsigned or tampered requests get 403 before the handler runs. | `twilio_webhooks.py:15` (unchanged); test `test_status_rejects_unsigned_and_tampered` |
| Replay of a captured signed callback (R/T) | Twilio signatures carry no nonce, so replay is possible. But `CallSid` is a signed field, so a replay can only re-close the same call, which is idempotent (`external` returns `None`, no write, no event). It cannot target another SID. ACCEPTED RISK. | `state_machine.close_message` external branch |
| Signed noise creates Redis keys (D) | No `create=True`. Unknown SID raises `KeyError`, which maps to 204 with no key written. Missing or blank `CallSid` raises `ValueError` from `_update`, which also maps to 204. | `twilio_webhooks.status` |
| Status value abuse (T/E) | Exact-match `frozenset` of the 5 terminal statuses. Anything else (including `in-progress`, case variants and empty) returns 204 with no Redis access. | `twilio_webhooks.TERMINAL_STATUSES` |
| Callback grants authority (E) | The callback can only close. Closing revokes the approval digest and clears Rose. It never transfers and never chooses a destination (ADR-001). | `close_message` |
| Info disclosure via dashboard event (I) | The closing event is a state snapshot only (no transcript or evidence). `publish_call` still redacts any text. | `events.publish_call` |
| Stale relay keeps acting after the external close (T) | Detach (`relay_id=None`) makes `begin_turn(relay_id=...)` and relay-scoped `close_message` no-ops. The relay poll exits within `CONTROL_POLL_SECONDS`. | `close_message` external branch; `ws_relay.py:201-203` (unchanged) |
| Import cycle / module move (maintainability) | `events.py` imports only `json` and `.security.redact`. It must never import `dashboard_api`, `twilio_webhooks` or `ws_relay`. | `backend/app/events.py` |

Trust-boundary table (architecture-overview §6, row "Twilio HTTP webhooks"): changed, not new. Update the row text to say that `/status` now mutates state (close only) on terminal statuses for known SIDs, that replay is idempotent, and that unknown SIDs create nothing (Step 7). No new dependency, secret, shell, path or SQL surface.

## Source File Changes

### Step 1: backend/app/events.py (NEW)
- **CS reference:** CS-007 change 1
- **What to change:** Create the module with a one-line docstring. Move `STREAM = "scamshield:dashboard:events"` (from `dashboard_api.py:18`) and `async def publish_call(...)` (from `dashboard_api.py:29-42`) here **verbatim**. Imports: `import json` and `from .security import redact`. Nothing else.
- **Functions/classes affected:** `STREAM`, `publish_call`
- **Lines to modify:** new file (~25 lines)
- **Side effects:** Imported by `dashboard_api`, `ws_relay` and `twilio_webhooks`. It must not import any of them.

### Step 2: backend/app/dashboard_api.py
- **CS reference:** CS-007 change 1
- **What to change:** Delete the `STREAM` assignment (`:18`) and the `publish_call` body (`:29-42`). Add `from .events import STREAM, publish_call  # re-exported: tests and older callers use dashboard_api.*`. `stream_events` stays here and keeps using the module-global `STREAM` (now the imported name). Remove the imports that become unused: `json` (`:3`) and `redact` from the `.security` import (`:15`, keep `require_dashboard`). The `rose` handler (`:127-131`) keeps calling `publish_call` unchanged.
- **Functions/classes affected:** module imports, `STREAM`, `publish_call` (removed definitions), `stream_events` (unchanged)
- **Lines to modify:** `:3`, `:15`, `:18`, `:29-42`
- **Side effects:** `main.py` imports `dashboard_api`. Tests reference `dashboard_api.STREAM` (`test_adversarial.py:236`), `api.publish_call`, `api.stream_events` and `api.STREAM` (`test_dashboard_api.py:50-63`). The re-export keeps all of them working.

### Step 3: backend/app/ws_relay.py
- **CS reference:** CS-005
- **What to change:** `:17` `from .dashboard_api import publish_call` becomes `from .events import publish_call`. No other change. In particular, the control-poll exit at `:200-203` and the `finally` at `:306-309` stay as they are. Their behavior after an external close is described in the Design decision.
- **Functions/classes affected:** import only
- **Lines to modify:** `:17`
- **Side effects:** `ws_relay` no longer imports `dashboard_api`. That is fine, because `main.py` imports both.

### Step 4: backend/app/state_machine.py
- **CS reference:** CS-004 item 8 (amended)
- **What to change:** Extend `close_message` (`:238-251`) with `external: bool = False`. Inside `close`, after the existing `relay_id` and `unless_rose` guards and before `pipe.delete(key)`:
  ```python
  if external:
      if s.state == CallState.MESSAGE_CLOSED:
          return None  # already closed: whoever closed it owns the dashboard event
      s.relay_id = None  # live relay exits on its next poll; its finally then skips publishing
  ```
  Return annotation becomes `CallSnapshot | None`. Docstring: "`external=True`: Twilio reported the call over; returns None if it was already closed." The `_update` wrapper is unchanged (it re-SETs the unchanged snapshot, which is harmless).
- **Functions/classes affected:** `CallStateMachine.close_message`
- **Lines to modify:** `:238-251`
- **Side effects:** Callers `ws_relay.end_call` (`:146`), the relay `finally` (`:307`), `twilio_webhooks.hangup_call` (`:98`) and the tests all use the default `external=False`, so their behavior is identical.

### Step 5: backend/app/twilio_webhooks.py
- **CS reference:** CS-006 change 1 (amended)
- **What to change:** Add `from .events import publish_call`. Add the module constant `TERMINAL_STATUSES = frozenset({"completed", "failed", "busy", "no-answer", "canceled"})`. Replace `status()` (`:26-28`):
  ```python
  @router.post("/status", status_code=204)
  async def status(request: Request) -> Response:
      fields = await request.form()  # cached; require_twilio_form already parsed and verified it
      if fields.get("CallStatus") in TERMINAL_STATUSES:
          sid = str(fields.get("CallSid", ""))
          machine = CallStateMachine.from_env()
          try:
              closed = await machine.close_message(sid, external=True)
              if closed is not None:
                  await publish_call(machine, sid, closed)
          except (KeyError, ValueError):
              pass  # Unknown or missing SID: a callback never creates state.
          finally:
              await machine.redis.aclose()
      return Response(status_code=204)
  ```
  Non-terminal statuses never construct a client.
- **Functions/classes affected:** `status`, new `TERMINAL_STATUSES`, imports
- **Lines to modify:** imports (`:11-13`), `:26-28`
- **Side effects:** `dashboard_api` and `ws_relay` import `twilio_webhooks`. Because `twilio_webhooks` imports `events` and `events` imports only `security`, there is no cycle. The existing `test_signed_form[/twilio/status]` posts `in-progress`, so it never reaches Redis and stays green.

### Step 6: tests (see New Test Scenarios)

### Step 7: docs (for Requirements Sync / docs pass, not code)
- `docs/design/component-specs/CS-004-state-machine.md` item 8: document `external=True` (returns None if already closed, detaches relay).
- `docs/design/component-specs/CS-006-twilio-webhooks.md` change 1: replace snapshot-first with the in-transaction flag. Mark it implemented in PLAN-003.
- `docs/design/component-specs/CS-007-dashboard-api.md` change 1: mark it implemented.
- `docs/design/architecture-overview.md` §6, row "Twilio HTTP webhooks": add the `/status` state-mutation note and the replay/idempotency analysis.
- FR-014, US-018 and the traceability matrix: `implementation_status: implemented`, with the new test ids.

## New Test Scenarios

### tests/test_status_callback.py (NEW)
- **FR reference:** FR-014, US-018, FR-012
- **Fixtures needed:** A `system` fixture shaped like `test_adversarial.system`: env `PUBLIC_BASE_URL=https://demo.test` and `TWILIO_AUTH_TOKEN=test-secret`, one shared `CallStateMachine(FakeRedis())` returned by a monkeypatched `CallStateMachine.from_env`, `Mock` for `twilio_webhooks.update_call`, `twilio_webhooks.send_sms` and `ws_relay.update_call`, and `ws_relay.classify_turn` set to benign. Import `FAMILY, LINE, SID, classification, connect, setup, signed` from `test_adversarial` (as `test_disconnect.py` does). Add a helper `status(client, sid, call_status, signed=True)` that signs `"https://demo.test/twilio/status"` over `{"CallSid": sid, "CallStatus": call_status}`. Add a helper `closing_events(redis, sid)` that reads `xrange(events.STREAM)` and counts entries whose JSON has `callSid == sid` and `state == "MESSAGE_CLOSED"`. Use `asyncio.run` / `client.portal.call` only. No pytest-asyncio.
- **Test cases:**
  1. `test_terminal_callback_closes_revokes_and_publishes_once` (parametrized over the 5 terminal statuses). Setup: `start(SID)`, `begin_turn`, `apply_risk(..., 40)`, `issue_approval` gives a token. POST the signed status twice. Both return 204. `snapshot(SID).state == MESSAGE_CLOSED`. `approve_transfer(SID, token, authenticated=True)` is False. `closing_events == 1`. The snapshot after the second POST equals the snapshot after the first.
  2. `test_unknown_or_missing_sid_creates_no_state`. `completed` for `"CA-unknown"` and for an empty CallSid both return 204. `snapshot("CA-unknown")` raises `KeyError`. The Redis keyspace has no `scamshield:{*}:state` key, and `xlen(STREAM) == 0`.
  3. `test_non_terminal_statuses_change_nothing` (parametrized: `initiated`, `ringing`, `in-progress`, `queued`, `Completed`). Each returns 204. State stays `SCREENING` with the token still redeemable, and `xlen(STREAM) == 0`.
  4. `test_status_rejects_unsigned_and_tampered`. With no signature, 403. Signed for `in-progress` but posted with `completed`, 403. State is unchanged and there are no events.
  5. `test_events_module_reexported`. `dashboard_api.STREAM is events.STREAM`, `dashboard_api.publish_call is events.publish_call`, `ws_relay.publish_call is events.publish_call`, `twilio_webhooks.publish_call is events.publish_call`, and `dashboard_api.stream_events` is callable.
  6. `test_terminal_callback_ends_live_relay_without_duplicate_event` (parametrized `rose` False/True). `connect` + `setup(ws, SID)`. For `rose=True`, in one `portal.call`: `apply_risk(SID, begin_turn, 75)` then `set_rose(SID, enabled=True)`. POST signed `completed` and get 204. `ws.receive_json()` raises `WebSocketDisconnect` within the poll interval, with no `{"type":"end"}` and no `update_call`. Afterwards the state is `MESSAGE_CLOSED`, `rose_active` is False, and `closing_events == 1`, which proves the relay `finally` did not re-publish.
  7. `test_callback_after_relay_closed_does_not_republish`. `connect` + `setup`, then leave the ws context (client disconnect, so the relay `finally` closes and publishes). Then POST `completed` and get 204. `closing_events == 1`.
- **ACs covered:** see map below.

### tests/test_state_machine.py
- **FR reference:** FR-006, FR-014
- **ACs to cover:** FR-014.3 AC-1 at unit level
- **Test description:** `test_close_message_external_is_idempotent_and_detaches`. After `attach("A", "relay")`, `close_message("A", external=True)` returns a snapshot with `MESSAGE_CLOSED` and `relay_id is None`. A second call returns `None`. `close_message("A", relay_id="relay")` then returns a snapshot whose `relay_id != "relay"` (the relay finally will not publish). `close_message("missing", external=True)` raises `KeyError`.
- **Fixtures needed:** none (`CallStateMachine(FakeRedis())`, `asyncio.run`)

### AC-to-test map
| AC | Test |
|----|------|
| FR-014.1 AC-1 | `test_ws_relay.py::test_signed_form[/twilio/status]` (existing), `test_status_callback.py::test_status_rejects_unsigned_and_tampered` |
| FR-014.2 AC-1 | `test_terminal_callback_closes_revokes_and_publishes_once` |
| FR-014.2 AC-2 | `test_terminal_callback_closes_revokes_and_publishes_once` (token redeem fails) |
| FR-014.2 AC-3 | `test_unknown_or_missing_sid_creates_no_state` |
| FR-014.3 AC-1 | `test_terminal_callback_closes_revokes_and_publishes_once` (double POST), `test_state_machine.py::test_close_message_external_is_idempotent_and_detaches` |
| FR-014.3 AC-2 | `test_non_terminal_statuses_change_nothing` |
| US-018 AC-1 | `test_terminal_callback_closes_revokes_and_publishes_once`, `test_terminal_callback_ends_live_relay_without_duplicate_event` |
| Single publish (ADR-013) | `test_terminal_callback_ends_live_relay_without_duplicate_event`, `test_callback_after_relay_closed_does_not_republish` |
| Re-export compatibility (CS-007 change 1) | `test_events_module_reexported`; existing `test_dashboard_api.py`, `test_adversarial.py:234-236` |

## Build & Test Verification
- Build command: `python -m pip install -r requirements.txt` (no build step)
- Test command: `.venv/Scripts/python -m pytest -q`
- Expected: the 84 baseline tests pass unchanged, plus the new ones (about 19 with parametrization). Also check that `python -c "import backend.app.events, backend.app.twilio_webhooks, backend.app.dashboard_api"` imports cleanly.

## Risk Assessment
- High-impact files: `state_machine.close_message`, which the relay, `hangup_call` and the tests call. Mitigation: a keyword-only parameter defaulting to `False`, so default behavior is byte-identical. `dashboard_api` exports are covered by the re-export.
- Backward compatibility: the stream format and name are unchanged. Twilio sends the same 204. Existing tests need no edits.
- Behavior change to accept: a terminal callback for a call whose relay is still attached ends that relay within `CONTROL_POLL_SECONDS` (0.25 s). It does so silently (just `ws.close()`, no `end` frame, no `update_call`), even when Rose is active or the disconnect timer is armed. This is safe because Twilio only sends a terminal status once the call is over, so there is no live audio to protect. The relay's poll exits before it evaluates the Rose deadline or the disconnect deadline. `end_call` therefore cannot run, and no second `update_call(completed)` is issued. If `end_call` is already mid-flight, its `close_message(relay_id=...)` sees the detached relay and returns `False`, so it skips `update_call`. That call is redundant anyway.
- Ordering: Twilio does not guarantee callback order. A late `ringing` after `completed` is ignored (non-terminal), and a duplicate `completed` is a no-op.
- Operational: Twilio only calls `/twilio/status` if the number's "Call status changes" URL (or `StatusCallback`) is configured. No code sets it. This is a deployment note for API.md/README.
- Platform: none (pure Python and Redis; fakeredis in tests).

## New Requirements (if any)
None. All behavior is covered by FR-014 / US-018. Doc amendments are listed in Step 7.
