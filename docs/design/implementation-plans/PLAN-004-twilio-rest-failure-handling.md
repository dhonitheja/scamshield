---
id: "PLAN-004"
title: "NFR-003.6/.7 Twilio REST failure handling and alert claim release"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement NFR-003 items 6 and 7 per ADR-014: one Twilio REST wrapper with an SDK timeout, 2-attempt terminal end/hangup (state always closed), single-attempt transfer (502 / empty TwiML, credential consumed), release_alert on pre-delivery SMS failure, /twilio/sms never 500s on Twilio or config errors, class-only error logs."
addresses_fr: ["FR-008", "FR-009", "FR-010", "FR-015"]
addresses_nfr: ["NFR-003", "NFR-002", "NFR-001"]
addresses_us: ["US-007", "US-008", "US-009", "US-013", "US-020"]
constrained_by_adrs: ["ADR-001", "ADR-002", "ADR-006", "ADR-007", "ADR-010", "ADR-011", "ADR-012", "ADR-014", "ADR-016", "ADR-017"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-004: NFR-003.6/.7 Twilio REST failure handling and alert claim release

## Summary
All Twilio REST calls go through one async wrapper, `twilio_call`. It runs the sync helper in a thread, the SDK client carries a hard HTTP timeout, and every failure is converted into one typed `TwilioCallError` with a class-only log line. Terminal actions (SMS/dashboard hangup, relay `end_call`) get 2 attempts and always leave the state closed. Transfer gets 1 attempt and maps to 502 on the dashboard or empty TwiML on SMS, with the credential consumed. A send that fails before Twilio accepts it releases the alert claim via a new `release_alert`, so a later turn re-sends.

Security-Impact: YES, but no new trust boundary. Four existing rows in architecture-overview §6 change:
- **"Twilio REST (outbound)":** gains a timeout, bounded retry and class-only logging. The D threat is mitigated and the PLANNED note is removed.
- **"Caregiver SMS (inbound)":** an unconfigured channel now returns 403 instead of 500, and there is no 500 after a GETDEL'd code.
- **"Caregiver SMS (outbound)":** a duplicate SMS is now possible (an accepted risk by ADR-014). The lost-alert PLANNED note is resolved.
- **"Environment / config":** the missing-phone drift is fixed.

ADR-001 is unchanged: the retry logic never changes a destination, and transfer is never retried.

### Design decisions (resolving the open points in the change request)
1. **How the timeout is set (verified against installed twilio 9.14.0).** `Client(sid, token, http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_SECONDS))`. `TwilioHttpClient.__init__(..., timeout: float | None, max_retries=None)` passes `timeout` to `requests.Session.send`. `Client(...).http_client.timeout` is readable, so it is testable without network. A timeout raises `requests.exceptions.ConnectTimeout`/`ReadTimeout`, not a Twilio exception, so the wrapper must catch broadly. `max_retries` stays unset: retries are ours, not urllib3's. `TWILIO_TIMEOUT_SECONDS = 4` is a constant, not env (YAGNI).
2. **Wrapper shape.** It lives in `twilio_webhooks`: `async def twilio_call(fn, *args, attempts=1, **kw)`. It calls `asyncio.to_thread(fn, *args, **kw)` and catches `Exception`, which covers `TwilioRestException`, `requests` timeouts and connection errors, `RuntimeError` from `phone()` inside `send_sms`, and `KeyError` from a missing `TWILIO_ACCOUNT_SID`. It logs one line per failed attempt and sleeps `TWILIO_RETRY_BACKOFF_SECONDS = 0.5` between attempts. After the last attempt it raises `TwilioCallError` (plain `Exception` subclass) `from None`. Rationale:
   - The callers pass `fn` by their own module global, so the existing test monkeypatches of `twilio_webhooks.send_sms`/`update_call` and `ws_relay.update_call` keep working unchanged.
   - A single typed error means `call_errors` needs one new mapping. Mapping raw exceptions there would have been wrong: `KeyError` from `os.environ` would become 404 "Unknown call", and FR-010.5 AC-1 already calls that a bug.
   - `TwilioCallError` must NOT subclass `ValueError`, `KeyError` or `RuntimeError`, because those would be remapped.
   - Every exception class is retried, including 4xx and config errors. That is harmless at 2 attempts on idempotent ops and keeps the wrapper branch-free (`# ponytail:` comment).
3. **Retry matrix.**

   | Call site | attempts | Why |
   |-----------|----------|-----|
   | `hangup_call` `update_call(status="completed")` | 2 | Terminal and idempotent on Twilio's side (ADR-014). State was closed first (fail-closed). |
   | `ws_relay.end_call` `update_call(status="completed")` | 2 | Same terminal action as hangup. ADR-014 says "terminal end/hangup". FR-015 AC-1 "exactly once" still holds on the success path, and a failed end gets one more attempt (the ADR Consequences say so). `end_call` keeps its own `try/except` + `event=end_call_failed` log, so the socket close is never skipped (FR-015.3). |
   | `transfer_call` `update_call(twiml=<Dial>)` | 1 | Retrying risks a duplicate dial (ADR-014 rejected alternative). |
   | `notify_risk` `send_sms` | 1 | The retry is the next turn via `release_alert`. An in-task retry would push the alert task past `ALERT_WAIT_SECONDS`. |
4. **Where "pre-delivery" ends.** It ends when `send_sms` returns, i.e. `messages.create` returned without raising, inside the single wrapper attempt. Any exception from after `claim_alert` returned True up to that point releases the claim. That covers the code `SET`, `issue_approval` errors other than the handled `ValueError`, and `twilio_call` raising `TwilioCallError`. The claim is released, then the exception is re-raised so `deliver_alert` logs it. A `ReadTimeout` after Twilio actually accepted the message is indistinguishable from a failed send. It is treated as pre-delivery, and a duplicate is the accepted cost (ADR-014: "prefer a duplicate to a lost Urgent").
   - The call code `SET` for the failed attempt is **not** deleted. If the ambiguous SMS did arrive, its HANGUP must still work. It is call-bound and TTL'd.
   - The undelivered approval token is superseded when the next Review re-issues it, because `issue_approval` overwrites the digest.
   - `release_alert` is wrapped so that its own failure (e.g. Redis) never masks the original error.
   - `CancelledError` is not caught. Alert tasks are never cancelled (`asyncio.wait` only), so a shutdown-time loss is accepted.
5. **`ALERT_WAIT_SECONDS` stays 5, with a new justification.** `requests`' timeout applies to connect and to each socket read separately, not as a total deadline. A single send can therefore take up to about 2×4 s before the SDK gives up. The `asyncio.wait` bound stays the hard limit on close latency. The SDK timeout's job is different: it guarantees the abandoned worker thread terminates, which was the actual ADR-014 gap, and with it in place the thread no longer leaks. `TWILIO_TIMEOUT_SECONDS = 4 < ALERT_WAIT_SECONDS` means a single stalled connect or read resolves inside the wait. The wait only has to cover the claim (FR-015 AC-2: the claim is taken before close), and an in-flight send finishes or releases after close harmlessly: `release_alert` on a closed call is a no-op. Replace the `ponytail:` comment at `ws_relay.py:37` accordingly. A plain `gather` is NOT adopted.
6. **`/twilio/sms` config error: 403 (not empty TwiML).** CS-006 change 2 and API.md ("A mismatch returns 403") both say 403. An unconfigured channel cannot authenticate the sender, so treating it as an unrecognized channel is fail-closed. The From/To check runs before any Redis access, so no code is consumed on this path. After the channel check, the only other config `RuntimeError` is `phone("SENIOR_PHONE_NUMBER")` in `transfer_call`. That one returns empty TwiML (uniform response, FR-009.6). It is raised before `approve_transfer`, so neither the code nor the token is consumed (FR-010.1 AC-2).
7. **`/twilio/sms` Twilio failure: empty TwiML.** `except (KeyError, ValueError, RuntimeError, TwilioCallError)` returns `<Response/>`. For HANGUP the code was already GETDEL'd and the state is closed. After a failure the call is still ended by the relay (it sees `MESSAGE_CLOSED` on its next poll, closes the socket, and `<Connect>` has no follow-on verb). For APPROVE the token is consumed and the state is `APPROVED_TRANSFER` (documented).
8. **Dashboard hangup failure: 502.** CS-007 item 3 lists only transfer for 502. Hangup raising `TwilioCallError` after closing the state also maps to 502, through the same `call_errors` mapping and with no extra code. The state is closed and the credential consumed. The 502 tells the caregiver the Twilio leg was not confirmed instead of falsely reporting 204 "requested completion".
9. **Logs.** The wrapper uses `logging.getLogger(__name__).error("event=twilio_error op=%s attempt=%d/%d error_class=%s http_status=%s", fn.__name__, n, attempts, type(exc).__name__, getattr(exc, "status", None))`. It never logs the SID, numbers, body, `str(exc)` or `exc_info`. `deliver_alert` becomes `"event=alert_failed error_class=%s"`. Also, `logging.getLogger("twilio.http_client").setLevel(logging.WARNING)` is set at import, because the SDK's INFO request log prints the URL, which contains the Account SID and Call SID. The app sets no root level today, so this is a one-line guard against a future INFO config. NFR-006 `sms_sent`/`call_ref` (CS-006 change 5) is out of scope (ADR-017 run).

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| NFR-003 | Resilience | Item 6 (Twilio REST failures: no unhandled 500, retry policy), item 7 (alert not lost on send failure) |
| NFR-002 | Privacy / redaction | No SID, phone, body or exception message in logs (ADR-011, ADR-017 log rule) |
| NFR-001 | Security | 403 fail-closed for an unconfigured SMS channel; transfer never retried |
| FR-008 | SMS alerts | FR-008.2 AC-1 (at most one *successful* SMS per band; wording change per ADR-014), FR-008.3 AC-1 (regression), FR-008.7 AC-1 |
| FR-009 | SMS commands | FR-009.1 AC-1, AC-2 (now 403, not 500), FR-009.4 AC-1 (regression), FR-009.5 AC-1, FR-009.6 AC-1 (uniform empty TwiML on Twilio failure) |
| FR-010 | Call control | FR-010.1 AC-2, FR-010.3 AC-1 (state closed even on Twilio failure), FR-010.4 AC-1 (to_thread kept), FR-010.5 AC-1 (missing SID is no longer 404: 502 or empty TwiML) |
| FR-015 | High-risk disconnect | FR-015.1 AC-1 (exactly once on success, regression), FR-015.1 AC-2 (regression), FR-015.3 AC-1 (now through the wrapper) |
| US-007/008/009/013/020 | Caregiver SMS, controls, auto-disconnect | Failure paths of each |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-014 | One wrapper with SDK timeout; terminal 2 attempts fail-closed; transfer 1 attempt -> 502 / empty TwiML; `release_alert` on pre-delivery failure | Implemented as decided. Decisions 1-8 pin down the open details. |
| ADR-001 | Deterministic code controls calls; destinations only from config | The wrapper is a transport. The Dial target is still `phone("SENIOR_PHONE_NUMBER")`. Transfer is never retried. |
| ADR-002 | All transitions through WATCH/MULTI `_update` | `release_alert` is one `_update` transition. No schema change (reuses `review_alert_claimed`/`urgent_alert_claimed`). |
| ADR-006 | Hashed single-use credentials | Credentials are never un-consumed on failure (ADR-014 rejected alternative). A re-issued Review token overwrites the digest. |
| ADR-007 | Call-bound TTL'd SMS codes; HANGUP/APPROVE only; claim-before-send | Claim-before-send kept. Release is compensation only. The code from the failed send is kept so an ambiguous delivery's HANGUP still works. |
| ADR-010 | Signatures over `PUBLIC_BASE_URL` | Untouched. The signature dependency runs before the 403 channel check. |
| ADR-011 | Redact at output boundaries | No new text output. Logs carry class names only. |
| ADR-012 | Relay-owned disconnect timer | `end_call` structure unchanged. Only the `to_thread` line becomes `twilio_call(..., attempts=2)`. |
| ADR-016 | Resource bounds (later run) | A client is still built per call (shared client is ADR-016's job). This plan adds the timeout ADR-016 depends on. No Redis lifespan change. |
| ADR-017 | Observability: no PII in logs | The class-only log format follows the existing `end_call_failed` precedent. |

## ADR Conflicts (if any)
None with accepted ADRs. Requirement and design wording to amend (Requirements Sync, Step 8):
- FR-009.1 says "an unset or invalid setting SHALL fail (RuntimeError, 500)". It becomes 403.
- FR-008.2 "one SMS per band" becomes "at most one successful SMS per band; a failed pre-delivery send may be retried on a later turn" (ADR-014 Consequences).
- CS-005 item 6 puts the release in `deliver_alert`. This plan puts it in `notify_risk`, which is the only place that knows `band` (matches CS-006 change 3).
- CS-007 item 3 lists only transfer for 502. This plan also maps hangup failure to 502 (decision 8). `StateContention` -> 503 belongs to ADR-016 and is NOT in scope.

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| D: a hung Twilio API pins a worker thread forever (`asyncio.wait_for` cannot stop threads) | SDK-level `TwilioHttpClient(timeout=4)`. The `ALERT_WAIT_SECONDS=5` outer bound stays. | `twilio_webhooks.client()`; `ws_relay.py:37` comment |
| E/T: retry causes a duplicate transfer to the senior | Transfer uses `attempts=1`. Only idempotent `status="completed"` is retried. | `transfer_call`, `hangup_call`, `ws_relay.end_call` |
| E: failed transfer lets the credential be replayed | The credential stays consumed (no un-consume path). A re-POST gets 409 or empty TwiML. | `transfer_call` (unchanged order: `approve_transfer` before `twilio_call`) |
| Fail-open: Twilio failure leaves the call screening-open | State is closed **before** the REST call in hangup and `end_call`, and stays closed on every failure path. The relay exits on `MESSAGE_CLOSED`. | `hangup_call`, `end_call` |
| S: unconfigured caregiver channel (env missing) acted on or 500'd | `phone()` `RuntimeError` in the channel check maps to 403 before any Redis access. No `None == None` comparison is possible (try/except around the comparison, not a nullable lookup). | `twilio_webhooks.sms` |
| I: Twilio exception text (echoes numbers, SIDs) or SDK INFO log leaks PII | Log `error_class`, `op`, attempt and `http_status` only. Never `str(exc)`/`exc_info`. Pin the `twilio.http_client` logger to WARNING. | `twilio_call`, `deliver_alert`, module import |
| I: duplicate alert SMS after an ambiguous timeout | ACCEPTED RISK (ADR-014). Each SMS carries an independent call-bound code. A re-issued approval token supersedes the earlier one (single valid digest). | `notify_risk`, `issue_approval` (unchanged) |
| D: compensation failure masks the original error | `release_alert` is wrapped in its own `try/except Exception: pass`, and the original exception is re-raised. | `notify_risk` |
| R: failed actions invisible | `event=twilio_error` per attempt. Dashboard gets 502 (not a false 204). | `twilio_call`, `call_errors` |

Trust boundaries (architecture-overview §6): **none new**. Changed rows are "Twilio REST (outbound)", "Caregiver SMS (inbound)", "Caregiver SMS (outbound)" and "Environment / config" (text in Step 8). New dependency: none. `requests` is already a transitive dependency of `twilio`, is only caught generically, and is not imported by app code. Tests import `requests.exceptions` to simulate timeouts. No secrets, shell, paths, SQL or deserialization are touched.

## Source File Changes

### Step 1: backend/app/state_machine.py — `release_alert`
- **CS reference:** CS-004 item 7
- **What to change:** Add after `claim_alert` (`:220-236`):
  ```python
  async def release_alert(self, call_sid: str, band: str) -> None:
      """Undo claim_alert after a send that failed before Twilio accepted it (ADR-014)."""
      if band not in ("Review", "Urgent"):
          raise ValueError("Unknown alert band")

      def release(s, *_):
          if s.state != CallState.MESSAGE_CLOSED:
              if band == "Review":
                  s.review_alert_claimed = False
              else:
                  s.urgent_alert_claimed = False

      await self._update(call_sid, release)
  ```
  It is idempotent and does nothing on a closed call. Unknown SID raises `KeyError` (no `create`).
- **Functions/classes affected:** new `CallStateMachine.release_alert`
- **Lines to modify:** insert after `:236`
- **Side effects:** none. New method, no snapshot field change.

### Step 2: backend/app/twilio_webhooks.py — client timeout, wrapper, error type
- **CS reference:** CS-006 change 2, DI-001 "Planned handling"
- **What to change:**
  - Imports (`:1-14`): add `import logging`, `from twilio.http.http_client import TwilioHttpClient`.
  - Module constants after `TERMINAL_STATUSES` (`:17`): `TWILIO_TIMEOUT_SECONDS = 4`, `TWILIO_RETRY_BACKOFF_SECONDS = 0.5`, `log = logging.getLogger(__name__)`, and `logging.getLogger("twilio.http_client").setLevel(logging.WARNING)  # SDK INFO logs URLs carrying Account/Call SIDs`.
  - `class TwilioCallError(Exception): """Twilio REST call failed after all attempts; message carries no call data."""`
  - `client()` (`:52-53`): `return Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"], http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_SECONDS))`.
  - New wrapper (after `update_call`, `:61-62`):
    ```python
    async def twilio_call(fn, *args, attempts=1, **kw):
        # ponytail: retries every error class; only idempotent ops get attempts > 1
        for attempt in range(1, attempts + 1):
            try:
                return await asyncio.to_thread(fn, *args, **kw)
            except Exception as exc:
                # Twilio errors echo numbers and SIDs: class and HTTP status only.
                log.error("event=twilio_error op=%s attempt=%d/%d error_class=%s http_status=%s",
                          getattr(fn, "__name__", "twilio"), attempt, attempts,
                          type(exc).__name__, getattr(exc, "status", None))
            if attempt < attempts:
                await asyncio.sleep(TWILIO_RETRY_BACKOFF_SECONDS)
        raise TwilioCallError(getattr(fn, "__name__", "twilio"))
    ```
    `getattr(fn, "__name__", ...)` is needed because tests pass `Mock`s, which have no `__name__` unless named. Raising outside the `except` block means no chaining of the PII-bearing original.
- **Functions/classes affected:** `client`, new `twilio_call`, new `TwilioCallError`, constants
- **Lines to modify:** `:1-17`, `:52-62`
- **Side effects:** `send_sms`/`update_call` keep their sync signatures. Every test that patches them still works.

### Step 3: backend/app/twilio_webhooks.py — `notify_risk` release on pre-delivery failure
- **CS reference:** CS-006 change 3
- **What to change:** In `notify_risk` (`:69-99`), wrap everything after `if not await machine.claim_alert(sid, band): return` (from the code loop at about `:81` through the send at `:99`) in:
  ```python
  try:
      ...existing code loop, body build, issue_approval block...
      await twilio_call(send_sms, body)
  except Exception:
      # Pre-delivery failure (ends when send_sms returns): free the band so a later turn re-sends.
      try:
          await machine.release_alert(sid, band)
      except Exception:
          pass
      raise
  ```
- **Functions/classes affected:** `notify_risk`
- **Lines to modify:** `:79-99`
- **Side effects:** `ws_relay.deliver_alert` sees `TwilioCallError` (or a Redis error) instead of the raw exception. It already catches `Exception`.

### Step 4: backend/app/twilio_webhooks.py — transfer and hangup through the wrapper
- **CS reference:** CS-006 change 2
- **What to change:**
  - `transfer_call` `:108`: `await twilio_call(update_call, sid, twiml=ET.tostring(root, encoding="unicode"))` (attempts=1). Order unchanged: `phone()`, then `approve_transfer`, then REST. Add a comment: `# One attempt: a retry could dial twice. The credential stays consumed on failure (ADR-014).`
  - `hangup_call` `:113`: `await twilio_call(update_call, sid, status="completed", attempts=2)`. `close_message` stays first (fail-closed).
- **Functions/classes affected:** `transfer_call`, `hangup_call`
- **Lines to modify:** `:102-113`
- **Side effects:** Dashboard and `/sms` callers must handle `TwilioCallError` (Steps 5 and 6).

### Step 5: backend/app/twilio_webhooks.py — `/twilio/sms` never 500s
- **CS reference:** CS-006 change 2
- **What to change:** In `sms()` (`:116-141`):
  - Replace the channel check (`:119-120`) with:
    ```python
    try:
        trusted = (fields.get("From") == phone("CAREGIVER_PHONE_NUMBER")
                   and fields.get("To") == phone("TWILIO_PHONE_NUMBER"))
    except RuntimeError:
        trusted = False  # Unconfigured channel cannot authenticate the sender: fail closed.
    if not trusted:
        raise HTTPException(403, "Unrecognized caregiver channel")
    ```
  - `:137`: `except (KeyError, ValueError, RuntimeError, TwilioCallError):` with the comment `# Expired/stale/replayed command, missing SENIOR_PHONE_NUMBER, or Twilio failure (code/token already consumed): uniform empty TwiML.`
- **Functions/classes affected:** `sms`
- **Lines to modify:** `:119-120`, `:137-138`
- **Side effects:** none outside the module. `RedisError` still surfaces as 500. That belongs to ADR-016 and is out of scope.

### Step 6: backend/app/dashboard_api.py — 502 mapping
- **CS reference:** CS-007 item 3 (partial: the Twilio part only)
- **What to change:** In `call_errors` (`:64-71`) add `except twilio_webhooks.TwilioCallError: raise HTTPException(502, "Twilio call update failed") from None`. Order does not matter because it is not a `KeyError`/`ValueError` subclass.
- **Functions/classes affected:** `call_errors` (used by `transfer` `:94`, `hangup` `:101`, `issue_token`, `rose`)
- **Lines to modify:** `:64-71`
- **Side effects:** `transfer` and `hangup` return 502 on Twilio failure. Other endpoints never raise it.

### Step 7: backend/app/ws_relay.py — `end_call` through the wrapper, logs, ALERT_WAIT comment
- **CS reference:** CS-005 items 1(d), 4, 6
- **What to change:**
  - `:19` `from .twilio_webhooks import notify_risk, twilio_call, update_call`. Keep importing `update_call` by name: tests patch `ws_relay.update_call`, and `end_call` passes the module global so the patch is honored.
  - `:156` `await twilio_call(update_call, sid, status="completed", attempts=2)`. Keep the surrounding `try/except Exception` and the `event=end_call_failed reason=%s error_class=%s` log. `error_class` will now read `TwilioCallError`, and the wrapper's per-attempt log carries the root class.
  - `:37` comment: `# Hard bound on close latency: requests' timeout is per connect/read, not total. TWILIO_TIMEOUT_SECONDS (4) only guarantees the abandoned send thread ends (ADR-014).`
  - `deliver_alert` `:111-115`: `except Exception as exc: logging.getLogger(__name__).error("event=alert_failed error_class=%s", type(exc).__name__)`.
- **Functions/classes affected:** `end_call`, `deliver_alert`, import, comment
- **Lines to modify:** `:19`, `:37`, `:111-115`, `:156`
- **Side effects:** existing `test_disconnect.py::test_update_call_failure_still_closes_and_logs_without_pii` now sees 2 calls and +0.5 s. It still asserts `end_call_failed` and `RuntimeError` (from the wrapper line), and that `"sid"` and the exception message are absent. None of `event=twilio_error op=update_call attempt=… error_class=… http_status=…` contains the substring "sid". Code Author: keep it that way, and do not name the op field `callsid` or similar. No edit is needed to that test.

### Step 8: docs (Requirements Sync / docs pass, not code)
- `docs/design/architecture-overview.md` §6:
  - **"Twilio REST (outbound)":** replace "No SDK timeout, no failure compensation: PLANNED" with "SDK timeout 4 s (`TwilioHttpClient`), one wrapper `twilio_call`, terminal ops 2 attempts fail-closed, transfer 1 attempt, class-only logs (ADR-014, PLAN-004)".
  - **"Caregiver SMS (inbound)":** add "unconfigured channel returns 403; Twilio or config failure after a consumed code returns empty TwiML, never 500".
  - **"Caregiver SMS (outbound)":** replace the lost-alert PLANNED note with "pre-delivery send failure releases the band claim (`release_alert`); duplicate SMS possible after an ambiguous timeout: ACCEPTED RISK (ADR-014)".
  - **"Environment / config":** remove the "Missing phone env yields a 500" drift.
- `docs/API.md`:
  - `/twilio/sms`: an unset or invalid channel setting returns 403. A Twilio failure returns `<Response/>`, the HANGUP code is consumed and the call state closed, and an APPROVE token is consumed.
  - `/api/calls/{sid}/transfer` and `/hangup`: 502 when the Twilio update fails. The credential is consumed. For hangup the state is already closed.
- `NFR-003` items 6 and 7: move to implemented, with the retry policy and compensation stated. FR-008.2 wording (ADR-014). FR-009.1 (403). FR-010.5 AC-1 (now 502 / empty TwiML, not 404). FR-015.3 (wrapper, 2 attempts).
- CS-004 item 7, CS-005 item 6 (release in `notify_risk`), CS-006 changes 2 and 3, CS-007 item 3 (Twilio part implemented, hangup 502 too, `StateContention` still planned), DI-001 table row `Client(...)`: mark implemented with PLAN-004.
- Traceability matrix: NFR-003 rows and the new test ids.

## New Test Scenarios

Conventions: `fakeredis.aioredis.FakeRedis`, `asyncio.run` or `client.portal.call` (no pytest-asyncio), `TestClient`, `RequestValidator(...).compute_signature`, `Mock` for `send_sms`/`update_call`. No network. Simulate timeouts with `requests.exceptions.ReadTimeout()` and Twilio errors with `TwilioRestException(500, "https://api.twilio.com/x", "+14155550002 CA1 boom")`. The message deliberately carries PII so the log tests have something to catch. Monkeypatch `twilio_webhooks.TWILIO_RETRY_BACKOFF_SECONDS` to 0 in the new fixture.

### tests/test_twilio_failures.py (NEW)
- **FR reference:** NFR-003.6/.7, FR-008, FR-009, FR-010, FR-015.3
- **Fixtures needed:** A `family` fixture shaped like `test_twilio_webhooks.family` (same env, plus `DASHBOARD_TOKEN=family`, `TWILIO_ACCOUNT_SID=ACtest`), with one shared `CallStateMachine(FakeRedis())` via a patched `from_env`, `send`/`update` Mocks on `hooks`, backoff 0. Yield a namespace with `client`, `machine`, `send`, `update` and helpers:
  - `sms(body)`: signed, like the existing helper.
  - `alert(sid, risk)`: `start` (first time only), `begin_turn`, `apply_risk`, then `notify_risk` once, returning the exception or None.
  - `api(path, json)`: with `Authorization: Bearer family`.
- **Test cases:**
  1. `test_client_carries_sdk_timeout`: `hooks.client().http_client.timeout == hooks.TWILIO_TIMEOUT_SECONDS == 4`. `logging.getLogger("twilio.http_client").getEffectiveLevel() >= logging.WARNING`.
  2. `test_twilio_call_attempts_and_typed_error` (parametrize exc in {ReadTimeout, TwilioRestException}): `fn = Mock(side_effect=exc)`. `attempts=2` raises `TwilioCallError` with `fn.call_count == 2`, and `__cause__`/`__context__` is None. `attempts=1` gives 1 call. `Mock(side_effect=[exc, "ok"])` with `attempts=2` returns `"ok"`.
  3. `test_sms_hangup_retries_then_closes` (parametrize exc): `alert("CA1", 85)`, extract the code, `update.side_effect = exc`. `HANGUP <code>` returns 200 with body `<Response/>`. `update.call_count == 2`, both calls `("CA1", status="completed")`. `snapshot("CA1").state == MESSAGE_CLOSED`. A repeated HANGUP keeps `update.call_count == 2` (code consumed).
  4. `test_sms_approve_failure_empty_twiml_token_consumed` (parametrize exc): `alert("CA1", 45)`, extract code and token, `update.side_effect = exc`. APPROVE returns 200 `<Response/>`. `update.call_count == 1` (no retry). State `APPROVED_TRANSFER`. `approve_transfer("CA1", token, authenticated=True)` is False.
  5. `test_dashboard_transfer_failure_502_token_consumed` (parametrize exc): `alert("CA1", 45)` or `/token {"action":"transfer"}`. `update.side_effect = exc`. `/api/calls/CA1/transfer` returns 502 with `update.call_count == 1`. Repeating with the same token returns 409.
  6. `test_dashboard_hangup_failure_502_state_closed`: hangup token via `/token`, `update.side_effect = TwilioRestException(...)`. Response 502, `update.call_count == 2`, state `MESSAGE_CLOSED`. Repeat returns 409.
  7. `test_sms_unconfigured_channel_403` (parametrize: delenv `CAREGIVER_PHONE_NUMBER`, delenv `TWILIO_PHONE_NUMBER`, set `CAREGIVER_PHONE_NUMBER=not-a-number`): first SET a code key `code_key("ABCDEF0123") -> "CA1"`. `HANGUP ABCDEF0123` returns 403 (not 500). The code key still exists. `update` not called.
  8. `test_sms_missing_senior_number_empty_twiml_nothing_consumed`: `alert("CA1", 45)`, then `delenv("SENIOR_PHONE_NUMBER")`. APPROVE returns 200 `<Response/>`. `update` not called. State `AWAITING_APPROVAL`. `approve_transfer(token, authenticated=True)` is True (FR-010.1 AC-2).
  9. `test_alert_send_failure_releases_claim_then_resends_once` (parametrize band via risk 45 -> `review_alert_claimed`, 85 -> `urgent_alert_claimed`; exc in {ReadTimeout, TwilioRestException}): `send.side_effect = [exc, None, None]`.
     - Turn 1: `alert` raises `TwilioCallError` and the claim flag is False.
     - Turn 2: `alert` succeeds, `send.call_count == 2`, flag True.
     - Turn 3: `alert` sends nothing, `send.call_count == 2` (no duplicate on success).
     - For Review, the turn-2 token is redeemable and the turn-1 token (parsed from `send.call_args_list[0]`) is not.
  10. `test_alert_config_error_releases_claim`: `send = Mock(side_effect=RuntimeError("Configure TWILIO_PHONE_NUMBER ..."))`. The flag is released after the raise. Pins down that "pre-delivery" includes non-Twilio errors inside the send.
  11. `test_deliver_alert_logs_class_only` (caplog ERROR): `ws_relay.deliver_alert(machine, "CA1", snapshot, signals)` with `send.side_effect = TwilioRestException(500, uri, "+14155550002 CA1 boom")`. It does not raise. Log contains `alert_failed`, `TwilioCallError`, `twilio_error` and `TwilioRestException`. None of `+14155550002`, `CA1`, `boom`, `Traceback`, the code, or the body text `"risk"` appears.
  12. `test_end_call_through_wrapper` (two cases, using `test_disconnect.fake_ws`/`contained` helpers or local equivalents):
      - (a) `ws_relay.update_call = Mock(side_effect=[ReadTimeout(), None])`: `end_call(...)` returns True, `call_count == 2`, no `end_call_failed` in caplog, state closed, `ws.close` awaited.
      - (b) always raises: `call_count == 2`, `end_call_failed` logged, state `MESSAGE_CLOSED`, socket closed.
  13. `test_failure_logs_carry_no_pii` (caplog ERROR): run cases 3, 4 and 9 with exc `TwilioRestException(404, uri, "+14155550002 +14155550003 CA1 secret")`. Log contains `event=twilio_error` and `http_status=404`. None of `+1415555000`, `CA1`, `secret`, `Traceback`, the HANGUP code, or the APPROVE token appears.
- **ACs to cover:** see map.

### tests/test_state_machine.py
- **FR reference:** FR-008, NFR-003.7
- **Test description:** `test_release_alert_reclaims_and_skips_closed_calls`:
  - `claim_alert("A","Review")` is True, then `release_alert("A","Review")`, then `claim_alert` is True again (with risk 40-69 set via `begin_turn`/`apply_risk`). Same for Urgent at 75.
  - `release_alert` is idempotent (calling it twice is fine).
  - After `close_message("A")`, `release_alert` leaves the flag unchanged and `claim_alert` is False.
  - `release_alert("A","Other")` raises `ValueError`. `release_alert("missing","Review")` raises `KeyError`.
- **Fixtures needed:** none

### Existing tests: expected unchanged
`test_twilio_webhooks.py`, `test_adversarial.py`, `test_disconnect.py` (incl. the PII test, now 2 attempts), `test_rose_mode.py`, `test_status_callback.py` and `test_dashboard_api.py` need no edits. On the success path every patched Mock is called exactly as before (positional SID, same kwargs).

### AC-to-test map
| AC | Test |
|----|------|
| NFR-003.6 (no unhandled 500; retry policy) | `test_twilio_call_attempts_and_typed_error`, `test_sms_hangup_retries_then_closes`, `test_sms_approve_failure_empty_twiml_token_consumed`, `test_dashboard_transfer_failure_502_token_consumed`, `test_dashboard_hangup_failure_502_state_closed`, `test_end_call_through_wrapper` |
| NFR-003.6 (SDK timeout) | `test_client_carries_sdk_timeout`; ReadTimeout parametrization in cases 2-5, 9, 12 |
| NFR-003.7 (alert not lost) | `test_alert_send_failure_releases_claim_then_resends_once`, `test_alert_config_error_releases_claim`, `test_state_machine.py::test_release_alert_reclaims_and_skips_closed_calls` |
| NFR-002 / ADR-017 (no PII in logs) | `test_failure_logs_carry_no_pii`, `test_deliver_alert_logs_class_only`, existing `test_disconnect.py::test_update_call_failure_still_closes_and_logs_without_pii` |
| FR-008.2 AC-1 (at most one successful per band) | case 9 turn 3; existing `test_twilio_webhooks.py::test_max_one_alert_per_band_and_closed_transfer_gate` |
| FR-008.7 AC-1 | `test_deliver_alert_logs_class_only`; existing adversarial coverage |
| FR-009.1 AC-1/AC-2 (403, now incl. unconfigured) | `test_sms_unconfigured_channel_403`; existing `test_authenticated_hangup_ignores_optouts_and_replay` |
| FR-009.4 AC-1 | case 3 repeat HANGUP |
| FR-009.6 AC-1 (uniform body) | cases 3, 4, 8 assert `<Response/>` |
| FR-010.1 AC-2 | `test_sms_missing_senior_number_empty_twiml_nothing_consumed` |
| FR-010.3 AC-1 (closed even on failure) | cases 3, 6 |
| FR-010.4 AC-1 (to_thread) | `twilio_call` uses `asyncio.to_thread`; exercised by all cases |
| FR-010.5 AC-1 (not 404) | case 5/6 (502). Optionally add `delenv("TWILIO_ACCOUNT_SID")` with the real `update_call`: this gives `KeyError` inside the thread, then `TwilioCallError`, then 502 with no network (the client is never built). |
| FR-015.1 AC-1 (exactly once on success) | existing `test_disconnect.py::test_contained_call_disconnects_after_delay` |
| FR-015.3 AC-1 | `test_end_call_through_wrapper` (b); existing PII test |
| ADR-014 transfer not retried | cases 4, 5 (`call_count == 1`) |

## Build & Test Verification
- Build command: `python -m pip install -r requirements.txt` (no build step; no new dependency)
- Test command: `.venv/Scripts/python -m pytest -q`
- Expected: all 110 baseline tests pass unchanged, plus the new ones (about 30 with parametrization). Also check `python -c "import backend.app.main"` (no import cycle: `dashboard_api` already imports `twilio_webhooks`).

## Risk Assessment
- **High-impact files.** `twilio_webhooks` is imported by `ws_relay`, `dashboard_api` and `main`. The helper signatures (`send_sms`, `update_call`, `notify_risk`, `transfer_call`, `hangup_call`) are unchanged, and the additions are new names only.
- **Behavior changes to accept:**
  - Dashboard transfer and hangup can now return 502. The dashboard client (CS-009) shows the non-2xx generically, so no UI change is required. Flag this for a later UX pass.
  - `/twilio/sms` with missing env returns 403 instead of 500.
  - The Review/Urgent band may send more than one SMS if an earlier send failed.
  - A failed `end_call` makes a second `update_call`.
- **Latency.** The worst-case `end_call` with Twilio stalled is about 2×(4+4) + 0.5 ≈ 16.5 s before `ws.close()`. The state is already closed, and `{"type":"end"}` was already sent (which ends `<Connect>`), so the caller experiences an ended call. A fast 5xx costs about 0.5 s.
- **(Superseded by PLAN-010: the state is now reverted.) Failed transfer leaves `APPROVED_TRANSFER`.** The relay keeps the socket until the next caller prompt. `begin_turn` raises `ValueError`, which gives a 1008 close, and the `finally` closes the state, so the approved caller is dropped rather than connected. This is fail-closed and consistent with ADR-014 (credential consumed), but it is not explicitly decided there. See Ambiguities.
- **Urgent lost if the caller goes silent.** The release only helps if another assessed turn happens before the disconnect or silence end. Accepted under ADR-014 ("a later turn can retry").
- **Global logger level.** `twilio.http_client` is pinned at import. Harmless, but it is process-wide.
- **Platform:** none (pure Python; the thread timeout comes from `requests`).

## Ambiguities for the orchestrator
1. Dashboard hangup failure is mapped to 502 (decision 8). CS-007 item 3 only names transfer. The alternative is 204 because the state is closed, but 502 was chosen because it is honest.
2. After a failed transfer the state stays `APPROVED_TRANSFER`. Closing it explicitly (`close_message`) is not in ADR-014. The plan leaves the state as is and documents the de facto drop on the next prompt. RESOLVED in PLAN-010: `cancel_transfer` reverts the state to SCREENING/REVIEW after a failed transfer and the relay skips caller turns during the transfer window (ADR-014 v1.1).
3. A missing `SENIOR_PHONE_NUMBER` on the **dashboard** transfer still raises `RuntimeError`, which gives a 500 (out of scope: the ask covered `/twilio/sms`). Nothing is consumed. Mapping it to 502 would mean adding `RuntimeError` to `call_errors`, which is too broad. It is left as a known drift for the ADR-016 run (FR-010.5 "distinct configuration error").
4. `TWILIO_TIMEOUT_SECONDS = 4` is a code constant, not env. Say so if an env knob is wanted.

## New Requirements (if any)
None. NFR-003 items 6 and 7 cover the behavior. Wording amendments to FR-008.2, FR-009.1, FR-010.5 and FR-015.3 are listed in Step 8.
