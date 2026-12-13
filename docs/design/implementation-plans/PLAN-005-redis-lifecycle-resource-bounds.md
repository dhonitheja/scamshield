---
id: "PLAN-005"
title: "NFR-004 resource bounds: shared Redis lifespan, state TTL, bounded WATCH retries, relay caps"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement NFR-004 items 4-8 per accepted ADR-016: one lifespan-owned Redis client with an ownership flag, a refreshed TTL on call-state keys, WatchError retries capped at 10 with a typed StateContention error (503 on the dashboard, fail-safe on webhooks/relay), and caps on caller turns, LLM history and prompt length."
addresses_fr: ["FR-006", "FR-009", "FR-010", "FR-012"]
addresses_nfr: ["NFR-004", "NFR-003", "NFR-002"]
addresses_us: ["US-019"]
constrained_by_adrs: ["ADR-001", "ADR-002", "ADR-003", "ADR-005", "ADR-006", "ADR-008", "ADR-009", "ADR-011", "ADR-012", "ADR-013", "ADR-014", "ADR-015", "ADR-016"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-005: NFR-004 resource bounds (Redis lifespan, state TTL, bounded retries, relay caps)

## Summary
This plan bounds every resource that can currently grow without limit. A FastAPI lifespan creates one Redis client that every request and socket shares, through the unchanged zero-arg `from_env()` seam. A per-machine ownership flag stops request handlers from closing that shared client. Call-state keys get a TTL that is refreshed on every write. `_update` stops retrying after 10 `WatchError`s and raises a typed `StateContention`. The relay caps caller turns, LLM history and prompt length. All of this follows ADR-016, and none of it grants authority.

**Security-Impact: YES. No new trust boundary is added.** Seven existing rows in architecture-overview §6 change, listed in the Security Considerations table:
- Twilio WebSocket
- Caller speech
- Redis
- Environment/config
- Dashboard REST/SSE
- Caregiver SMS (inbound)
- Twilio HTTP webhooks (`/status`)

Highest-priority open threat 3 ("Unbounded `caller_turns`, history and WATCH loop") becomes FIXED. Residual risks are recorded in that table.

## Requirements Addressed
| Req ID | Title | Relevant ACs |
|--------|-------|--------------|
| NFR-004 | Resource bounds | Item 4 (shared client + lifespan), item 5 (state TTL), item 6 (bounded `caller_turns`/history), item 7 (prompt cap), item 8 (WatchError limit). Items 1-3 are unchanged and must stay green. |
| US-019 | Operate a bounded, observable service | AC-1 (single pool created and closed by the lifespan). AC-2 (TTL expiry, bounded turns/history, capped retries). AC-3 is out of scope (run 6) and so is AC-4 (run 7). |
| FR-006 | Call state | Atomic transitions keep working under bounded retries. Exhaustion is a typed error and never a partial write. |
| FR-009 | SMS commands | FR-009.6 uniform response: `StateContention` joins the swallowed set (empty TwiML). HANGUP still terminates (see A-1). |
| FR-010 | Call control | Hangup on contention still issues the Twilio hangup (fail-safe). Transfer on contention is refused. |
| FR-012 | Dashboard API | `StateContention` maps to 503 with `Retry-After: 1`. |
| NFR-003 | Resilience | Contention fails closed: relay 1011, no transfer, no hang. |
| NFR-002 | Privacy | Prompt cap applies **after** `redact`, so truncation cannot leave an unredacted PII fragment (ADR-015 ingress point). |

## ADR Guardrails
| ADR ID | Decision (one line) | How this plan respects it |
|--------|---------------------|---------------------------|
| ADR-016 | Lifespan client + ownership flag; TTL with `ex=` on every SET (24 h, >600 s); 10 jittered WatchError retries then a distinct error (503 HTTP, fail-closed relay); cap turns/history/prompt (1000 chars) | Implemented as written. The optional read-only `snapshot()` is **not** adopted, because the human did not add it. A separate SSE client is **not** needed: `socket_timeout` stays unset (redis-py default `None`), so the 15 s `xread` block is safe on the shared pool (verified below). |
| ADR-002 | WATCH/MULTI optimistic transaction, hash-tagged keys | Same transaction. Only the loop bound and `ex=` on the existing SET change. Exhaustion never commits anything. |
| ADR-001 | LLMs have zero call-control authority | Caps prune data only. Overflow never changes state, issues a token or picks a destination. Contention denies (no transfer) or terminates (hangup), never escalates. |
| ADR-003 | Assessment-gated replies, fail-closed fallback | `assess` already returns `None` on any exception, which gives FALLBACK. `StateContention` in `assess` takes that path. |
| ADR-005 | Fixed weights, sticky peak | Pruning `caller_turns` keeps evidence from turns outside the window (`apply_classification` already does this), so risk only ratchets up. |
| ADR-006 | Approval digest with Redis TTL 1-300 s, single use | The approval key is untouched. Its TTL (≤300 s) is always shorter than the state TTL (>600 s). A transaction that exhausts its retries never commits a redeem. |
| ADR-008 | Rose cumulative 600 s cap | The state TTL is validated `> 600`, and every 0.25 s poll refreshes it while a relay is alive. |
| ADR-009 | SSE over a Redis stream with `xread block=15000` | No `socket_timeout` is set on the shared client. One pooled connection is held per open SSE stream. |
| ADR-011 / ADR-015 | Redact once at ingress | `clean = redact(prompt[:2*MAX_PROMPT_CHARS])[:MAX_PROMPT_CHARS]`: redact first, then truncate. Caller text is still redacted exactly once. |
| ADR-012 | Relay-local disconnect timer, `end_call` single hangup path | `end_call` is unchanged. A `StateContention` from its `close_message` falls through to the relay's existing `except RedisError` (1011 close, which ends the `<Connect>`). |
| ADR-013 | `/twilio/status` reconciles state | Unchanged. Contention gives 500, like a Redis outage (the existing test expects 500 for `RedisError`). The TTL is the backstop for any state left open. |
| ADR-014 | Twilio REST via `twilio_call`, 2 attempts for terminal ops | `hangup_call` still calls `twilio_call(update_call, ..., attempts=2)` even when the state write lost the race. |

## ADR Conflicts (if any)
None against an accepted ADR. There is one **component-spec deviation** for doc-sync:
- CS-004 planned item 1 says `class StateContention(RuntimeError)`. This plan uses `class StateContention(RedisError)` instead. Rationale:
  - `/twilio/sms` already catches `RuntimeError` as "missing phone config". A `RuntimeError` subclass would silently join that meaning.
  - `ws_relay.relay` already maps `RedisError` to close 1011. That is exactly the fail-closed behaviour ADR-016 asks for, at zero new relay code.
  - ADR-016 only requires "a distinct error", and `StateContention` stays distinct (dashboard maps it explicitly to 503).

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| DoS via unbounded Redis connections (per request/socket client) | One lifespan client per process. Request handlers get `owns_client=False`, and `aclose()` on it is a no-op. **Verified in installed redis 7.4.1** (`redis/asyncio/client.py` `Redis.aclose`, `connection.py` `ConnectionPool.disconnect`): `from_url` sets `auto_close_connection_pool=True`, so `client.aclose()` calls `pool.disconnect(inuse_connections=True)` and kills connections **in use by other tasks**. A per-request `aclose` on the shared client would therefore break concurrent relays and SSE streams, which is why ownership is mandatory. The pool reconnects lazily afterwards, so the failure would be intermittent and silent. | `state_machine.py` `CallStateMachine.__init__`/`aclose`/`from_env`/`connect`; `main.py` `lifespan` |
| DoS via unbounded WATCH retry (hang under contention) | `MAX_WATCH_RETRIES = 10`, then `StateContention`. Jitter is `random.uniform(0, 0.01)` s between attempts, so the worst case is ~100 ms. | `state_machine.py` `_update` |
| Contention must never grant authority (new failure mode on every authority path) | Dashboard: 503 for token/transfer/rose, with nothing committed (MULTI never executed). SMS APPROVE: empty TwiML and no transfer. The code is only GET'd and the token digest is untouched, so the caregiver can resend. SMS/dashboard HANGUP: the Twilio hangup is still issued (termination is the safe direction), and `/twilio/status` or the TTL closes the state later. Relay: 1011 close, which ends the call. `assess`: `None`, which gives FALLBACK and leaves the turn unassessed, so no approval can be issued (ADR-003). | `dashboard_api.py` `call_errors`; `twilio_webhooks.py` `sms`, `hangup_call`; `ws_relay.py` `relay` |
| Redis key leak (state keys never expire) | `pipe.set(key, ..., ex=CALL_STATE_TTL_SECONDS)` on every `_update` write. The default is 86400 s and the value is validated as an integer `> 600` at import (fail-fast, same pattern as `DISCONNECT_DELAY_SECONDS`). A live relay refreshes the TTL every 0.25 s via `snapshot()`. **Residual:** `attach(create=True)` after expiry would recreate a fresh SCREENING state. This is unreachable inside a live call because polling refreshes the TTL and Twilio caps call length well under 24 h. Accepted. | `state_machine.py` `call_state_ttl`, `_update` |
| Untrusted caller text size (memory, classifier cost/latency) | `MAX_PROMPT_CHARS = 1000`. The prompt is redacted on a bounded 2000-char prefix (bounds regex work) and then truncated to 1000. Truncating **after** redaction means a cut phone/card number cannot leave a sub-threshold, unredacted fragment in storage, the SMS, the SSE stream or the LLM. **Residual (accepted, A-3):** head-truncation means a caller could pad >1000 chars of benign speech in one utterance to push a cue out of that turn. Mitigations: no authority comes from a low score (ADR-001), each later turn is classified again, and the caregiver remains the authority. | `ws_relay.py` `relay` prompt branch |
| Unbounded `caller_turns` and LLM history | `MAX_CALLER_TURNS = 20` prunes the lowest turn id and never the latest (`verify` needs it as the max key). Evidence from pruned turns is kept by `apply_classification`, so risk only ratchets up. `MAX_HISTORY_MESSAGES = 40` trims from the front, leaves a user turn first, and runs before `begin_speech` so the in-flight playback entry is never touched. The interrupt prefix is capped at `MAX_PROMPT_CHARS`. | `ws_relay.py` `Conversation.trim`, `relay` prompt + interrupt branches |
| WebSocket frame size | **Not changed (out of ADR-016 scope).** The uvicorn default `--ws-max-size` (16 MiB) still bounds a single frame from a Twilio-signed peer. The STRIDE row is updated to say that prompt *length* is now bounded and frame size relies on the server default (A-4). | architecture-overview §6 (doc only) |
| New env var `CALL_STATE_TTL_SECONDS` | Validated integer `> 600`. An invalid value fails at import (no silent fallback to "never expire"). | `state_machine.py` `call_state_ttl` |
| New dependency | None. `random` and `contextlib` are stdlib. | — |

## Source File Changes

### backend/app/state_machine.py
- **CS reference:** CS-004 (planned items 1, 2, 3; item 4 read-only `snapshot()` NOT adopted)
- **What to change:**
  1. Imports: add `asyncio` and `random`. Change `from redis.exceptions import WatchError` to `from redis.exceptions import RedisError, WatchError`.
  2. Module-level, after `CallSnapshot` (follow the `ws_relay.disconnect_delay` pattern):
     ```python
     MAX_WATCH_RETRIES = 10
     shared_redis: Redis | None = None  # set by main.lifespan; None outside the app (tests, scripts)

     class StateContention(RedisError):
         """WATCH lost MAX_WATCH_RETRIES times; nothing was committed."""

     def call_state_ttl() -> int:
         value = int(os.getenv("CALL_STATE_TTL_SECONDS", "86400"))
         if value <= 600:  # must outlive the 600 s Rose budget (ADR-008)
             raise ValueError("CALL_STATE_TTL_SECONDS must exceed 600")
         return value

     CALL_STATE_TTL_SECONDS = call_state_ttl()

     def connect() -> Redis:
         return Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
     ```
     (`int("abc")` raises `ValueError` on its own, so no extra parse guard is needed.)
  3. `CallStateMachine.__init__(self, redis_client, *, token_ttl=120, owns_client=True)`: store `self.owns_client = owns_client`. The default `True` keeps every existing `CallStateMachine(FakeRedis())` and the tests' monkeypatched `from_env` closing their own client exactly as today.
  4. `from_env()` keeps its zero-arg signature: `return cls(shared_redis, owns_client=False) if shared_redis is not None else cls(connect())`. It reads the module global at call time.
  5. New `async def aclose(self)`: `if self.owns_client: await self.redis.aclose()`.
  6. `_update`: replace `while True:` with `for _ in range(MAX_WATCH_RETRIES):`. Inside the loop:
     - Change the SET to `pipe.set(key, json.dumps(asdict(snapshot)), ex=CALL_STATE_TTL_SECONDS)`. Read the module global at call time so tests can monkeypatch it.
     - On `except WatchError:` call `await asyncio.sleep(random.uniform(0, 0.01))` (`# ponytail: flat jitter; exponential backoff if contention is ever real`).
     - After the loop, `raise StateContention("call state contended")`. The message carries no SID.
  - Exceptions raised by `transition` (`ValueError`, `KeyError`) still propagate on the first attempt as today. A transition that raises never reaches SET, so no TTL refresh happens on refused actions, which is fine.
- **Functions/classes affected:** new `StateContention`, `call_state_ttl`, `connect`, `MAX_WATCH_RETRIES`, `shared_redis`, `CALL_STATE_TTL_SECONDS`; changed `CallStateMachine.__init__`, `from_env`, `_update`; new `CallStateMachine.aclose`.
- **Lines to modify:** imports `:1-15`; insert after `:50`; `__init__` `:53-57`; `from_env` `:59-61`; `_update` `:63-88`.
- **Side effects:** Imported by `ws_relay`, `twilio_webhooks`, `dashboard_api`, `main` (new) and every relay/webhook test. `CallSnapshot` gets no new fields, so the rolling-deploy concern in CS-004 does not apply. The approval key logic is unchanged.

### backend/app/main.py
- **CS reference:** CS-008 planned change 1 (only; health/logging/tooling are run 6 and run 7)
- **What to change:** Add the lifespan and pass it to `FastAPI(title="ScamShield", lifespan=lifespan)`:
  ```python
  @asynccontextmanager
  async def lifespan(app):
      state_machine.shared_redis = state_machine.connect()  # inside the running loop, never at import
      try:
          yield
      finally:
          client, state_machine.shared_redis = state_machine.shared_redis, None
          await client.aclose()
  ```
  - No `ping`: redis-py connects lazily, so the app starts with Redis down and tests never touch the network.
  - No `socket_timeout` and no `max_connections`.
  - The module global is reset to `None` before closing, so a later `asyncio.run` test never picks up a client bound to a dead loop.
- **Functions/classes affected:** new `lifespan`; `app` construction.
- **Lines to modify:** `:1-5`.
- **Side effects:** Every test using `with TestClient(app)` now runs the lifespan. It creates a lazy `Redis.from_url` client that never connects, because those tests monkeypatch `from_env` or override `get_machine`. Closing it does no I/O: `aclose` has `connection=None`, and `pool.disconnect` runs over an empty pool.

### backend/app/ws_relay.py
- **CS reference:** CS-005 planned item 5
- **What to change:**
  1. Constants next to `CONTROL_POLL_SECONDS`:
     - `MAX_PROMPT_CHARS = 1000`
     - `MAX_CALLER_TURNS = 20`
     - `MAX_HISTORY_MESSAGES = 40`

     Each gets a one-line justification comment (see "Chosen bounds" below). All are module globals read at call time, so tests can monkeypatch them.
  2. `Conversation.trim(self)`. It is called only on the prompt path, after `cancel(reply)` and before `begin_speech`, so no playback is in flight:
     ```python
     def trim(self) -> None:
         # Oldest first; Anthropic needs a user turn first (stream_reply slices to it anyway).
         del self.history[:max(0, len(self.history) - MAX_HISTORY_MESSAGES)]
         while self.history and self.history[0]["role"] != "user":
             del self.history[0]
     ```
     At the call site the last entry is the just-appended user turn, so the loop always stops at a user entry and the list is never emptied.
  3. `relay` prompt branch (`kind == "prompt"`, `msg.get("last") is True`):
     - Replace `clean = redact(prompt)` with `clean = redact(prompt[:2 * MAX_PROMPT_CHARS])[:MAX_PROMPT_CHARS]` (redact before truncating; the prefix bounds regex work).
     - After `caller_turns[turn_id] = clean`, add `while len(caller_turns) > MAX_CALLER_TURNS: del caller_turns[min(caller_turns)]`. `min` is never the latest key, because `turn_id` is monotonic per relay.
     - After `session.history.append({"role": "user", ...})`, call `session.trim()` before building `context`.
  4. `relay` interrupt branch: `session.interrupt(spoken[:MAX_PROMPT_CHARS])`. Assistant replies are ≤120 tokens, so the cap only matters for a malformed peer.
  5. `machine = CallStateMachine.from_env()` (`:189`) is unchanged. It now returns the shared-client machine under the lifespan.
  6. `finally` (`:296-313`):
     - Replace `await machine.redis.aclose()` with `await machine.aclose()`.
     - Wrap the `close_message` + `publish_call` block in `with suppress(RedisError):`, with the comment `# StateContention/outage on teardown: /twilio/status and the state TTL reconcile`. This lets a contended teardown end the socket cleanly instead of raising out of the ASGI handler, and `aclose()` still runs in the inner `finally`.
  7. No new `except` clause is needed: `StateContention` is a `RedisError`, so contention in `snapshot`/`begin_turn`/`end_call` hits the existing `except RedisError: await ws.close(code=1011)`. In `assess`, the existing `except Exception: return None` gives FALLBACK.
- **Functions/classes affected:** constants; `Conversation.trim` (new); `relay` (prompt branch, interrupt branch, `finally`).
- **Lines to modify:** constants after `:26`; `Conversation` `:62-110`; interrupt `:247-255`; prompt `:259-278`; finally `:296-313`.
- **Side effects:** Imported by `main` and by the tests (`test_ws_relay`, `test_disconnect`, `test_status_callback`, `test_rose_mode`, `test_adversarial`, `test_twilio_failures`). Behaviour is unchanged for calls under the caps.

### backend/app/dashboard_api.py
- **CS reference:** CS-007 planned changes 2 and 3
- **What to change:**
  - `get_machine`: replace `await machine.redis.aclose()` with `await machine.aclose()`. `/api/events` keeps using `machine.redis`. On the shared client the SSE `xread block=15000` holds one pooled connection per stream, and no `socket_timeout` is set, so no dedicated SSE client is needed.
  - `call_errors`: add `except StateContention: raise HTTPException(503, "Call state busy, retry", headers={"Retry-After": "1"}) from None`.
  - Import `StateContention` from `.state_machine`.
- **Functions/classes affected:** `get_machine`, `call_errors`.
- **Lines to modify:** import `:15`; `get_machine` `:20-25`; `call_errors` `:63-72`.
- **Side effects:** `test_dashboard_api` overrides `get_machine`, so no impact there.

### backend/app/twilio_webhooks.py
- **CS reference:** CS-006 (hangup/SMS); CS-004 item 3 call-site switch
- **What to change:**
  1. `status`: replace `await machine.redis.aclose()` with `await machine.aclose()`. Contention propagates as 500, the same as `RedisError` today, with no extra code.
  2. `sms`:
     - Add `StateContention` to the swallow tuple: `except (KeyError, ValueError, RuntimeError, TwilioCallError, StateContention):`. The uniform empty TwiML is kept (FR-009.6). APPROVE under contention never transfers.
     - Replace `await machine.redis.aclose()` with `await machine.aclose()`.
  3. `hangup_call(machine, sid)`: keep the hangup even if the state write lost the race (ending the call is the safe direction; A-1):
     ```python
     try:
         await machine.close_message(sid)
     except StateContention:
         pass  # fail-safe: still end the call; /twilio/status (ADR-013) or the state TTL closes the state
     await twilio_call(update_call, sid, status="completed", attempts=2)
     ```
  4. Import `StateContention` from `.state_machine`.
- **Functions/classes affected:** `status`, `sms`, `hangup_call`.
- **Lines to modify:** import `:16`; `status` `:43-51`; `hangup_call` `:146-148`; `sms` `:168-182`.
- **Side effects:** `dashboard_api.hangup` also calls `hangup_call`, so a dashboard hangup under contention returns 204 and the call ends (consistent with SMS). `transfer_call` is unchanged: contention in `approve_transfer` raises before `update_call`, which gives 503 on the dashboard and empty TwiML on SMS.

### Chosen bounds (justification, also goes in code comments and NFR-004)
| Bound | Value | Why |
|---|---|---|
| `CALL_STATE_TTL_SECONDS` | 86400 (env, int > 600) | ADR-016 default. It is far above Twilio's maximum call duration and the 600 s Rose budget. It keeps a closed call's state for a day of dashboard/debug visibility, and live relays refresh it every 0.25 s. |
| `MAX_WATCH_RETRIES` | 10, jitter U(0, 10 ms) | ADR-016. Contention per key is at most one relay poll (4/s) plus rare webhooks. Exhaustion means something pathological; worst-case added latency is ~100 ms. |
| `MAX_PROMPT_CHARS` | 1000 | ADR-016. That is ~170 words or ~70 s of continuous speech in one final utterance; real utterances are far shorter. It bounds the stored turn, SSE payload, SMS quote source and LLM input. |
| `MAX_CALLER_TURNS` | 20 | Classifier input is ≤ 20 × 1000 chars (~5k tokens), so it stays inside the classifier's 8 s / `RESPONSE_SECONDS` budget (NFR-005). Screening calls are typically under 10 turns, and containment disconnects after 45 s (FR-015). Older evidence is kept in state, so pruning cannot lower risk. |
| `MAX_HISTORY_MESSAGES` | 40 | 2 × `MAX_CALLER_TURNS`: one user turn plus one assistant reply per kept turn (reprompts/greeting are trimmed first). Screener input is bounded at ~40 × 1000 chars. |

## New Test Scenarios

The baseline is 135 passing. All new tests use `fakeredis.aioredis.FakeRedis`, `asyncio.run` inside sync tests, `fastapi.testclient.TestClient`, monkeypatched `CallStateMachine.from_env` / `ws_relay.classify_turn` / `ws_relay.stream_reply`, and signatures from `RequestValidator(TOKEN).compute_signature`. Reuse the helpers in `test_adversarial` (`connect`, `setup`, `signed`, `classification`). **WatchError injection:** `monkeypatch.setattr(redis.asyncio.client.Pipeline, "execute", ...)`. FakeRedis pipelines are `redis.asyncio.client.Pipeline` (verified), and only `_update` uses pipelines. Use a wrapper that raises `WatchError` N times, then delegates to the saved original.

### tests/test_state_machine.py (extend)
- **FR reference:** NFR-004 items 4, 5, 8; FR-006
- **ACs to cover:** NFR-004.4, .5, .8; US-019 AC-2
- **Test description:**
  - `test_state_ttl_set_and_refreshed_on_every_write`:
    - After `start`, `ttl(state_key)` is in `(86400-5, 86400]`.
    - Call `expire(state_key, 5)`, then `snapshot()`, and the TTL is back near 86400. This shows the read-path write refreshes it.
    - After `monkeypatch.setattr(state_machine, "CALL_STATE_TTL_SECONDS", 700)`, the next write gives TTL ≤ 700.
    - After `issue_approval`, the approval key TTL is ≤ `token_ttl` (unchanged).
    - After `delete(state_key)` (simulated expiry), `snapshot()` raises `KeyError`.
  - `test_call_state_ttl_env_bounds`: default 86400; `"601"` gives 601; `"600"`, `"0"`, `"-5"`, `"abc"` each raise `ValueError`. Mirrors `test_disconnect_delay_env_bounds`.
  - `test_watch_retries_bounded_then_state_contention`:
    - `execute` always raises `WatchError`.
    - `snapshot("A")` raises `StateContention`, which `isinstance(…, RedisError)`.
    - The attempt counter is exactly `MAX_WATCH_RETRIES`.
    - The stored raw JSON is byte-identical to before (nothing committed).
    - `issue_approval` under the same patch leaves no approval key.
  - `test_watch_retry_recovers_before_limit`: `WatchError` 9 times, then real `execute`. The transition commits and the counter is 10.
  - `test_client_ownership`:
    - `CallStateMachine(fake).aclose()` awaits `fake.aclose` (spy).
    - `CallStateMachine(fake, owns_client=False).aclose()` does not.
    - With `monkeypatch.setattr(state_machine, "shared_redis", fake)`, `from_env()` returns `.redis is fake` and `owns_client is False`.
    - With `shared_redis = None` and `state_machine.connect` monkeypatched to a sentinel, `from_env()` owns its client.
  - `test_pruned_window_keeps_earlier_evidence`:
    - Verify a high-weight signal on turn 1.
    - Then `apply_classification` for turn 5 with `caller_turns={5: benign}`, the window that excludes turn 1.
    - The evidence still contains turn 1's category, and `peak_risk`/`current_risk` do not drop (ADR-005 ratchet under pruning).
- **Fixtures needed:** a small `watch_failures(monkeypatch, n)` helper that returns a counter. No new fixture files.

### tests/test_resource_bounds.py (new)
- **FR reference:** NFR-004 items 4, 6, 7, 8; FR-009.6; FR-010; FR-012; US-019 AC-1/AC-2
- **ACs to cover:** NFR-004.4, .6, .7, .8; US-019 AC-1, AC-2
- **Test description:**
  - `test_lifespan_creates_one_shared_client_and_closes_once`:
    - Monkeypatch `state_machine.connect` to count calls and return one `FakeRedis` whose `aclose` is wrapped in an `AsyncMock(wraps=...)` spy. Do not monkeypatch `from_env`.
    - Inside `with TestClient(app)`: `state_machine.shared_redis is fake`.
    - Send two signed `/twilio/status` POSTs (`completed`, unknown SID) and expect 204 each.
    - Send one `/api/calls/X/rose` with `DASHBOARD_TOKEN` and expect 404.
    - `connect` was called exactly once, and the spy was not awaited (no premature close).
    - After exit, the spy was awaited once and `shared_redis is None`.
  - `test_relay_and_webhooks_do_not_close_shared_client`:
    - Under the same lifespan patch, run a full signed relay session (setup, one benign prompt, client close), with `classify_turn`/`stream_reply` stubbed.
    - Then send a signed SMS `HANGUP` for an unknown code.
    - The spy was not awaited until lifespan exit.
    - `client.portal.call(fake.get, state_key)` still works, and the call state is MESSAGE_CLOSED.
  - `test_dashboard_contention_returns_503`:
    - Use the dashboard fixture pattern (override `get_machine`) and `start("A")`, then patch `execute` to always raise `WatchError`.
    - `POST /api/calls/A/token {"action":"hangup"}` gives 503 with `Retry-After: 1`.
    - `POST /api/calls/A/transfer {"token":"x"}` gives 503, and `update_call` is not called.
  - `test_sms_contention_is_fail_safe`:
    - Store an SMS code for SID A in a REVIEW state with an issued token, then patch `execute`.
    - **APPROVE:** 200 `<Response/>`, `update_call` not called, the code key still present, the approval digest still present, and the state not APPROVED_TRANSFER.
    - **HANGUP** (new code): 200 `<Response/>`, and `update_call` called once with `status="completed"` (call ended despite contention).
  - `test_status_callback_contention_returns_500`:
    - Patch `execute` and run with `raise_server_exceptions=False`.
    - A terminal status for a known SID gives 500, the state is unchanged, and no closing event is in `events.STREAM`.
  - `test_relay_state_contention_closes_1011`:
    - Connect a relay. After the greeting, patch `execute` so the next 0.02 s poll's `snapshot()` raises `StateContention`.
    - The socket closes with code 1011, and no exception escapes the handler (the teardown `suppress(RedisError)` works).
    - `update_call` is never called with `twiml=` (no transfer).
  - `test_relay_caps_turns_history_and_prompt`:
    - Monkeypatch `ws_relay.MAX_CALLER_TURNS = 3` and `MAX_HISTORY_MESSAGES = 4`. Spy `classify_turn(turn, turns)` and `stream_reply(history)`.
    - Send 5 final prompts (wait for each reply's `last` token), then one 3000-char prompt.
    - Every recorded `turns` has len ≤ 3, with `max(turns) == turn` (latest kept). The last one has `len(turns[turn]) == 1000`.
    - Every recorded history has len ≤ 4 and `history[0]["role"] == "user"`.
    - The published user transcript text is ≤ 1000 chars.
  - `test_prompt_truncated_after_redaction`:
    - Send the prompt `"a" * 995 + " call 555-123-4567"`. The phone number straddles char 1000.
    - The stored turn (spy on `classify_turn`) and the SSE transcript contain no `555` digit fragment. They contain `[redacted]` or end before it.
- **Fixtures needed:** `lifespan_redis(monkeypatch)` returning `(fake, connect_counter, aclose_spy)`. Env setup mirrors `test_status_callback.system` (`PUBLIC_BASE_URL`, `TWILIO_AUTH_TOKEN`, `CAREGIVER_PHONE_NUMBER`, `TWILIO_PHONE_NUMBER`, `DASHBOARD_TOKEN`, fast `CONTROL_POLL_SECONDS`).

### tests/test_status_callback.py (adjust one existing test)
- **FR reference:** FR-014.2, NFR-004.4
- **ACs to cover:** existing W-2 test semantics
- **Test description:** In `test_terminal_callback_redis_error_returns_500_and_closes_client`, the `SimpleNamespace` machine gets `aclose=AsyncMock()`, and the assertion becomes `machine.aclose.assert_awaited_once()`, because the call site now uses `machine.aclose()`. The intent is unchanged.
- **Fixtures needed:** none.

### AC-to-test map
| AC | Test(s) |
|---|---|
| NFR-004.4 / US-019 AC-1: one shared client, closed once, never per request | `test_lifespan_creates_one_shared_client_and_closes_once`, `test_relay_and_webhooks_do_not_close_shared_client`, `test_client_ownership` |
| NFR-004.5 / US-019 AC-2: state TTL set and refreshed; approval TTL unchanged | `test_state_ttl_set_and_refreshed_on_every_write`, `test_call_state_ttl_env_bounds` |
| NFR-004.6 / US-019 AC-2: `caller_turns` and history bounded; latest turn kept; user-first history; risk never drops | `test_relay_caps_turns_history_and_prompt`, `test_pruned_window_keeps_earlier_evidence` |
| NFR-004.7: prompt ≤ 1000 chars, redacted before truncation | `test_relay_caps_turns_history_and_prompt`, `test_prompt_truncated_after_redaction` |
| NFR-004.8 / US-019 AC-2: retries capped, typed error | `test_watch_retries_bounded_then_state_contention`, `test_watch_retry_recovers_before_limit` |
| FR-012: contention gives 503 | `test_dashboard_contention_returns_503` |
| FR-009.6 / FR-010: contention gives empty TwiML; no transfer; hangup still ends the call | `test_sms_contention_is_fail_safe` |
| FR-014 / ADR-013: contention on `/status` gives 500, no false close | `test_status_callback_contention_returns_500` |
| NFR-003 / ADR-016 relay fail-closed | `test_relay_state_contention_closes_1011` |
| NFR-004.1-3 (regression) | existing suite (135) |

## Build & Test Verification
- Build command: `python -m pip install -r requirements.txt` (no new dependency)
- Test command: `python -m pytest -q` (Windows: `.venv\Scripts\python -m pytest -q`)
- Lint command: none configured (CLAUDE.md). Ruff/CI is run 7.
- Expected: the 135 existing tests pass, with only the one assertion in `test_status_callback.py` adjusted. About 14 new tests pass, giving ≈ 149 total. No network, no real Redis.

## Risk Assessment
- **High-change-impact files:**
  - `state_machine.py` is imported by every backend module and most tests. `_update` is the single choke point for every transition, so review the loop/`ex=` diff carefully.
  - `main.py` lifespan now runs in every `with TestClient(app)` test. It must stay network-free (no ping).
- **Shared-client hazard (verified in redis 7.4.1):**
  - Any leftover `machine.redis.aclose()` on a shared client disconnects **in-use** connections of concurrent relays/SSE streams. The code author must grep for and remove all three call sites (`ws_relay.relay` finally, `dashboard_api.get_machine`, `twilio_webhooks.status`/`sms`).
  - `notify_risk` and the dashboard hangup-token path use `machine.redis` for plain commands, which is fine.
- **Loop binding:**
  - The client must be created inside the lifespan (running loop), not at import.
  - The global is reset to `None` on shutdown so repeated `asyncio.run` tests never reuse a dead-loop client.
- **Backward compatibility:**
  - `CallStateMachine(redis)` defaults to `owns_client=True`, so existing constructors and the monkeypatched `from_env` lambdas behave exactly as before.
  - Existing keys without a TTL get one on their next write. Untouched legacy keys from before deploy never expire (acceptable for a demo; a one-off `EXPIRE` sweep is not planned).
- **Behaviour changes:**
  - Teardown `RedisError` is now suppressed in the relay `finally`. Previously it escaped the ASGI handler after the socket was already closed, so there is no client-visible change.
  - Dashboard hangup under contention returns 204 and ends the call, instead of erroring (A-1).
- **Platform:** none. Pure asyncio/stdlib; fakeredis supports `SET EX` inside MULTI (verified).
- **Overlap with later runs:**
  - Logging of `StateContention` (an `event=state_contention` log line) and `/readyz` belong to run 6 (ADR-017).
  - `.env.example` with `CALL_STATE_TTL_SECONDS` belongs to run 7 (ADR-018).

## Doc-sync list (for Requirements Sync / code reviewer)
- `docs/requirements/nonfunctional/NFR-004-resource-bounds.md`:
  - Move items 4-8 to "implemented" with the chosen values (TTL 86400 > 600 env; retries 10 + `StateContention`; turns 20; history 40; prompt 1000 redact-then-truncate).
  - Set `implementation_status: implemented`.
  - Add `tests/test_resource_bounds.py` to `test_files`.
  - Add `backend/app/twilio_webhooks.py` to `source_files`.
- `docs/requirements/user-stories/US-019-*.md`: tick AC-1 and AC-2 with test files. `implementation_status: partial`, because AC-3/AC-4 are still pending.
- `docs/requirements/functional/FR-009-sms-commands.md` FR-009.6: add `StateContention` to the swallowed list. HANGUP still issues the Twilio hangup under contention.
- `docs/requirements/functional/FR-010-call-control.md`: hangup under state contention still ends the call; transfer under contention is refused.
- `docs/requirements/functional/FR-012-dashboard-api.md`: 503 + `Retry-After: 1` on `StateContention`.
- `docs/requirements/traceability-matrix.md`: update the NFR-004 row status and test files, and the US-019 row.
- `docs/design/component-specs/CS-004-state-machine.md`:
  - Items 1-3 implemented (PLAN-005).
  - `StateContention(RedisError)` deviation and rationale.
  - Item 4 (read-only `snapshot()`) not adopted.
  - Interface lines for `__init__(…, owns_client=True)`, `from_env`, `aclose`, `connect`, `call_state_ttl`.
- `docs/design/component-specs/CS-005-ws-relay.md`: item 5 implemented (constants, `Conversation.trim`, redact-then-truncate, teardown `suppress(RedisError)`).
- `docs/design/component-specs/CS-006-twilio-webhooks.md`: `hangup_call` contention behaviour; `sms` catch list; `aclose()` call sites.
- `docs/design/component-specs/CS-007-dashboard-api.md`: changes 2-3 implemented. The SSE shares the pool (no dedicated client; `socket_timeout` unset).
- `docs/design/component-specs/CS-008-main.md`: change 1 implemented. Changes 2-4 are still planned.
- `docs/design/dependency-interfaces/DI-003-redis.md`:
  - `from_url` row: one client per process via lifespan.
  - `aclose` row: ownership-aware. Add the verified note that `aclose` disconnects in-use pool connections.
  - `WatchError` row: bounded at 10.
  - Keys: state TTL implemented.
- `docs/design/architecture-overview.md`:
  - §6 rows: Twilio WebSocket (prompt length bounded; frame size relies on the uvicorn default), Caller speech (redact-then-truncate), Redis (TTL, bounded WATCH, shared client implemented; auth/TLS still an accepted risk), Environment/config (`CALL_STATE_TTL_SECONDS`), Dashboard REST/SSE (503), Caregiver SMS inbound (contention gives empty TwiML; HANGUP still ends the call), Twilio HTTP webhooks (`/status` contention gives 500; TTL backstop).
  - Threat 3 becomes FIXED by PLAN-005.
  - §7: ADR-016 implemented.
- `docs/design/data-flow.md`: `:29` (shared client) and `:88` (TTL implemented).
- `docs/design/design-traceability.md`: `:105`, `:108` (ADR-016 implemented, PLAN-005).
- `docs/design/adrs/ADR-016-resource-bounds.md`: `evidence: "implemented"`. The README table is unchanged (status stays accepted).
- `docs/requirements/sdlc-metadata.yml`: add PLAN-005 to `develop.plans` and set `runtime.active_plan`.
- `CLAUDE.md` (**needs human/orchestrator sign-off; agents must not edit it unilaterally**):
  - Add the env var `CALL_STATE_TTL_SECONDS`.
  - Remove "main.py has no Redis lifespan…" from "Status vs spec".
  - Add `test_resource_bounds` to the test file list and update the passing count.
  - Add bounded retries/TTL to the `state_machine.py` bullet and caps to the `ws_relay.py` bullet.

## New Requirements (if any)
None. Every behaviour is covered by NFR-004 items 4-8 and US-019 AC-1/AC-2. The FR-009/010/012 edits are amendments to existing requirements (doc-sync above).

## Clarifications
<Appended by the Architect Clarifier if AMBIGUITIES were raised. Empty initially.>
