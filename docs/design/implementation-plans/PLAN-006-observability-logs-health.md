---
id: "PLAN-006"
title: "NFR-006 observability: JSON logs without PII, /healthz and /readyz"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement NFR-006 items 1-2 per accepted ADR-017: stdlib JSON-lines log formatter with no PII (existing event lines keep their fields), unauthenticated GET /healthz (liveness) and GET /readyz (shared Redis PING, 1 s bound, 200/503); covers US-019 AC-3."
addresses_fr: []
addresses_nfr: ["NFR-006", "NFR-002"]
addresses_us: ["US-019"]
constrained_by_adrs: ["ADR-001", "ADR-010", "ADR-011", "ADR-014", "ADR-015", "ADR-016", "ADR-017"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-006: NFR-006 observability (JSON logs, /healthz, /readyz)

## Summary
This plan adds a stdlib JSON-lines formatter that turns the existing `event=... key=value` log lines into JSON fields and never emits caller text, phone numbers, tokens, codes, SIDs or exception messages. It also adds unauthenticated `GET /healthz` and `GET /readyz` routes on `app`. `/readyz` PINGs the shared lifespan Redis client with a 1 s bound. The plan closes US-019 AC-3 and NFR-006 items 1-2. Item 3 (metrics) stays deferred, as ADR-017 says.

**Security-Impact: YES (low).** It adds two unauthenticated routes and a new log sink format. No secrets are handled, no dependency is added, and no call-control path changes.

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| NFR-006 | Observability: structured logs and health endpoint | Item 1 (health/readiness reports Redis reachability), item 2 (structured logs for call lifecycle, rejected signatures, classifier failures, Twilio REST errors; no PII). Item 3 is deferred by ADR-017. |
| NFR-002 | Privacy | Logs contain no PII. Redaction happens at the log boundary (`security.redact`). |
| US-019  | Operate a bounded, observable service | AC-3 (health endpoint returns status; structured logs omit PII). AC-4 is out of scope (run 7, ADR-018). |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-017 | JSON-lines via a small stdlib `logging.Formatter` with `ts, level, event, call_ref, error_class`; never log caller text, quotes, numbers, tokens or exception messages; `/healthz` and `/readyz` (PING, 1 s, 503) mounted on the app outside `/twilio` and `/api`; metrics deferred | Implemented exactly: `logging_setup.JsonFormatter` uses no new dependency, `call_ref = sha256(sid)[:8]`, and the formatter drops `exc_info` text and keeps only the class name. Routes go on `app` in `main.py`. No metrics. |
| ADR-016 | One lifespan-owned shared Redis client; `aclose` only by the lifespan | `/readyz` reads `state_machine.shared_redis` and never closes it. It does not build a `CallStateMachine` and does not call `connect()`. `None` (lifespan not running) → 503. |
| ADR-014 | Twilio errors log error class and `http_status` only | The `event=twilio_error op= attempt= error_class= http_status=` format string is unchanged. The formatter only re-shapes it into JSON. |
| ADR-011 / ADR-015 | Regex redaction at output boundaries; caller text redacted once at ingress | The formatter runs `redact()` on any free-text message (records without `event=`) and on each parsed value. New log lines never take caller text. |
| ADR-010 | Twilio signatures checked against `PUBLIC_BASE_URL` | Unchanged. The plan only adds a log line on the reject branch. Health routes are not under `twilio_webhooks.router`, so `require_twilio_form` does not apply to them. |
| ADR-001 | LLMs have no call-control authority | Not touched. Logging and probes are read-only. |

## ADR Conflicts (if any)
None. ADR-017 is accepted and this plan implements it as written. CS-008 change 3 names a new leaf module `logging_setup.py`, and this plan follows that.

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| Unauthenticated probe routes leak config or internals | Bodies are fixed literals only: `{"status":"ok"}`, `{"status":"ready"}`, `{"status":"redis_unreachable"}`. No exception text, Redis URL, version or env. GET only, no parameters. | `main.healthz`, `main.readyz` |
| `/readyz` used as a load or DoS lever on Redis | One PING per request, bounded by `asyncio.wait_for(..., READY_TIMEOUT_SECONDS=1.0)`. It reuses the shared pool and opens no new client per request. | `main.readyz` |
| PII in logs (caller text, phone numbers, OTPs, emails) | The formatter never emits `record.exc_info` / `exc_text` / `stack_info` (only `error_class=type(exc).__name__`). Free-text messages and every parsed value pass through `security.redact`. Free text is capped at 500 chars. | `logging_setup.JsonFormatter.format` |
| Call SID / tokens / HANGUP codes in logs | New call-scoped lines log `call_ref=call_ref(sid)` (8 hex chars of the SHA-256 digest), never the SID. Tokens and codes are never passed to a logger. A test asserts that the SID, phone, token and code are absent. | `logging_setup.call_ref`; call sites in `ws_relay`, `twilio_webhooks` |
| Third-party INFO logs carrying URLs with SIDs (Twilio SDK, httpx) | `twilio.http_client` stays pinned to WARNING (line kept in `twilio_webhooks`). `configure()` sets INFO only on the `backend.app` logger and leaves the root at its default WARNING, so httpx/anthropic INFO lines are not emitted. | `logging_setup.configure`; `twilio_webhooks` module top |
| New dependency | None. Stdlib `logging`, `json`, `hashlib`, `re`, `datetime` only. | n/a |

## Source File Changes
### backend/app/logging_setup.py (NEW, leaf module)
- **CS reference:** CS-008 change 3
- **What to change:** create about 40 lines.
  - `_KV = re.compile(r"(?<!\S)(\w+)=(\S+)")`.
  - `def call_ref(sid: str) -> str`: `hashlib.sha256(sid.encode()).hexdigest()[:8]`.
  - `class JsonFormatter(logging.Formatter)`, `format(record)`:
    1. `message = record.getMessage()`.
    2. `fields = {k: redact(v) for k, v in _KV.findall(message)}` when `"event=" in message`. Otherwise `fields = {"msg": redact(message)[:500]}`.
    3. If `record.exc_info` is set, add `fields.setdefault("error_class", record.exc_info[0].__name__)`, and never add the traceback or message.
    4. Then set the reserved keys last so a `key=value` token cannot override them: `ts` (`datetime.fromtimestamp(record.created, timezone.utc).isoformat()`), `level` (`record.levelname`), `logger` (`record.name`).
    5. Return `json.dumps(fields, separators=(",", ":"))`.
  - `def configure()`: idempotent. If no root handler has the attribute `_scamshield_json`, add a `logging.StreamHandler()` with `JsonFormatter()` and set the attribute. Then `logging.getLogger("backend.app").setLevel(logging.INFO)`. Do not touch the root level and do not touch uvicorn loggers.
  - Imports only `security.redact` from the app (security → config is already a leaf chain, so there is no cycle).
- **Functions/classes affected:** new `call_ref`, `JsonFormatter`, `configure`.
- **Lines to modify:** new file.
- **Side effects:** imported by `main`, `ws_relay`, `twilio_webhooks`, `security` (for `call_ref` only where needed). It has no import of app routers.

### backend/app/main.py
- **CS reference:** CS-008 changes 2, 3
- **What to change:**
  - `from . import logging_setup` and call `logging_setup.configure()` at module import, before `app = FastAPI(...)`. This needs no event loop, so the CS-008 import invariant holds.
  - Add the constant `READY_TIMEOUT_SECONDS = 1.0` (a module constant, not env config, because ADR-017 fixes it at 1 s; tests monkeypatch it).
  - `@app.get("/healthz") async def healthz(): return {"status": "ok"}`.
  - `@app.get("/readyz") async def readyz()`:
    1. `client = state_machine.shared_redis`.
    2. `try: await asyncio.wait_for(client.ping(), READY_TIMEOUT_SECONDS)`. A `None` client raises `AttributeError`, which is caught by the same branch.
    3. `except Exception: return JSONResponse({"status": "redis_unreachable"}, status_code=503)`.
    4. Otherwise `return {"status": "ready"}`.
    5. Do not log on failure: probes poll every few seconds and the 503 is the signal (see open decision D3).
  - Register both routes with decorators on `app` (not on a router) so neither `require_twilio_form` nor `require_dashboard` applies.
- **Functions/classes affected:** module top, new `healthz`, `readyz`; `lifespan` is unchanged.
- **Lines to modify:** imports and after `app = FastAPI(...)`.
- **Side effects:** none for importers. Every test that imports `app` now installs the root JSON handler once (output is captured by pytest, and `caplog` uses its own handler, so the existing `caplog.text` assertions are unaffected).

### backend/app/ws_relay.py
- **CS reference:** CS-005 (NFR-006 row)
- **What to change (NFR-006.2 events that are missing today):**
  - `relay`: on the invalid-signature branch before `ws.close(code=1008)`, add `log.warning("event=signature_rejected channel=ws")`. After `machine.attach(...)` succeeds, add `log.info("event=call_attached call_ref=%s", call_ref(sid))`.
  - `end_call`: after the `closed.relay_id != relay_id` guard (the call really closed here), add `log.info("event=call_closed call_ref=%s reason=%s", call_ref(sid), reason)`.
  - `assess`: change `except Exception:` to `except Exception as exc:` and add `log.warning("event=assessment_failed call_ref=%s error_class=%s", call_ref(sid), type(exc).__name__)` before `return None`. This covers classifier timeouts, schema errors and `StateContention`. `CancelledError` is a BaseException, so cancelled turns stay silent.
  - Add a module-level `log = logging.getLogger(__name__)` and switch the two existing `logging.getLogger(__name__).error(...)` calls to `log.error(...)`, with their format strings unchanged (`event=alert_failed error_class=%s`, `event=end_call_failed reason=%s error_class=%s`).
- **Functions/classes affected:** `relay`, `end_call`, `assess`, `deliver_alert` (cosmetic only).
- **Lines to modify:** around `deliver_alert`/`assess`/`end_call`/the top of `relay`.
- **Side effects:** none. The new lines are log-only and add no awaits.

### backend/app/twilio_webhooks.py
- **CS reference:** CS-006 (NFR-006 row)
- **What to change:**
  - `status`: when `closed is not None`, add `log.info("event=call_closed call_ref=%s reason=status_callback", call_ref(sid))`.
  - Keep `logging.getLogger("twilio.http_client").setLevel(logging.WARNING)` and both existing format strings (`event=twilio_error ...`, `event=alert_release_failed ...`) byte-for-byte.
- **Functions/classes affected:** `status`.
- **Side effects:** none.

### backend/app/security.py
- **CS reference:** CS-002
- **What to change:** in `require_twilio_form`, on the invalid-signature branch, add `log.warning("event=signature_rejected channel=form")` just before `raise HTTPException(403, ...)`. Add `log = logging.getLogger(__name__)`. Do not log the URL, path, signature or form fields.
- **Functions/classes affected:** `require_twilio_form`.
- **Side effects:** none.

## New Test Scenarios
### tests/test_observability.py (NEW)
- **FR reference:** NFR-006 items 1-2, US-019 AC-3, NFR-002
- **ACs to cover:** US-019 AC-3
- **Test description:**
  1. `test_healthz_ok_without_auth_or_redis`: `TestClient(app)` without entering the lifespan, with no `Authorization` and no `X-Twilio-Signature` → `GET /healthz` returns 200 `{"status":"ok"}`.
  2. `test_readyz_ready_with_shared_client`: monkeypatch `state_machine.connect` to return `FakeRedis()`, then `with TestClient(app)` → `GET /readyz` returns 200 `{"status":"ready"}`, with no auth headers.
  3. `test_readyz_503_when_ping_fails_without_detail`: the fake's `ping = AsyncMock(side_effect=ConnectionError("redis://:s3cret@db:6379"))` → 503, body exactly `{"status":"redis_unreachable"}`, and `"s3cret"` and `"redis://"` are not in `resp.text`.
  4. `test_readyz_bounded_when_ping_hangs`: `ping` is an async function that does `await asyncio.sleep(10)`, and `main.READY_TIMEOUT_SECONDS` is monkeypatched to 0.05 → 503 within less than 2 s wall time.
  5. `test_readyz_503_without_shared_client`: `state_machine.shared_redis` is `None` (no lifespan) → 503.
  6. `test_json_formatter_keeps_existing_event_fields`: format a `LogRecord` built from the exact `twilio_error` format string and args (`"update_call", 2, 2, "TwilioRestException", 404`) → `json.loads` gives `event=="twilio_error"`, `op`, `attempt=="2/2"`, `error_class`, `http_status=="404"`, plus `ts`, `level=="ERROR"`, `logger`. Repeat with the `alert_release_failed` format.
  7. `test_json_formatter_drops_pii_and_exception_text`: (a) the free-text record `"caller said 555-123-4567 code 123456 a@b.co"` gives `msg` with no digits run or email. (b) A record with `exc_info` from `ValueError("+15551234567 tok_abc")` gives output containing `"error_class":"ValueError"` and neither `tok_abc`, `+1555`, `Traceback` nor the message. (c) A `level=` token in the message cannot override the reserved `level`.
  8. `test_call_ref_is_short_digest_not_sid`: `call_ref(SID) == sha256(SID).hexdigest()[:8]` and `SID not in call_ref(SID)`.
  9. `test_configure_idempotent_and_twilio_logger_pinned`: calling `logging_setup.configure()` twice leaves exactly one root handler with `_scamshield_json`. `logging.getLogger("twilio.http_client").level == logging.WARNING`. `logging.getLogger("backend.app").getEffectiveLevel() == logging.INFO`.
  10. `test_lifecycle_and_failure_events_without_pii` (with `caplog.at_level(logging.INFO)`):
      - (a) `asyncio.run(ws_relay.assess(machine, SID, 1, turns, set()))` with `ws_relay.classify_turn` monkeypatched to raise `RuntimeError("+15551234567")` → returns `None`, and `caplog.text` has `event=assessment_failed`, `call_ref=<call_ref(SID)>`, `error_class=RuntimeError`, without the SID or phone.
      - (b) `POST /twilio/status` without a signature → 403 and `event=signature_rejected channel=form`.
      - (c) A signed `/twilio/status` `completed` for a started call (copy the `RequestValidator(TOKEN).compute_signature` pattern from `test_status_callback.py`) → `event=call_closed reason=status_callback` and the SID is absent.
      - (d) A WS upgrade with a bad signature → `event=signature_rejected channel=ws`.
- **Fixtures needed:** reuse the module-local `env` monkeypatch pattern (`PUBLIC_BASE_URL`, `TWILIO_AUTH_TOKEN`) and FakeRedis. Use no shared conftest. Reset `state_machine.shared_redis` in a fixture teardown.

### Existing tests
- No edits are expected. `test_disconnect.py::test_update_call_failure_still_closes_and_logs_without_pii` and `test_twilio_failures.py` assert on `caplog.text` (raw messages), which is unchanged. If the `call_attached`/`call_closed` INFO lines show up in any `caplog` assertion that expects absence, it would only be at ERROR level, so they are unaffected.

## Build & Test Verification
- Build command: `python -m pip install -r requirements.txt` (no new requirement)
- Test command: `python -m pytest -q`; focused: `python -m pytest tests/test_observability.py -q`
- Expected: all 154 existing tests pass, the new tests pass (about 164 total). Manual smoke test: `uvicorn backend.app.main:app`, then `curl :8000/healthz` returns 200. `curl :8000/readyz` returns 200 with Redis up and 503 within about 1 s with Redis stopped.

## Risk Assessment
- **High-impact files:** `main.py` (every test imports `app`). The `configure()` at import must stay idempotent and loop-free. `ws_relay.py` changes are log-only.
- **Backward compatibility:** the log text stays the same at the message level. Only the root handler's rendering becomes JSON. Operators grepping `event=twilio_error` should now match `"event":"twilio_error"`. Note this in CLAUDE.md.
- **Parsing ceiling:** `_KV` assumes values without spaces, which holds today (class names, ints, op names, reasons). A future `key=%s` with spaces is truncated at the first space, not leaked. Add a `ponytail:` comment at `_KV` naming this limit.
- **Readiness flap:** a 1 s PING can flap under load (ADR-017 negative consequence, accepted).
- **Platform:** none. Stdlib only; works on Windows/Linux and Python 3.11-3.13.
- **Docs to update (Requirements Sync / docs step):**
  - `NFR-006`: `implementation_status` → partial (items 1-2 implemented, item 3 deferred); `source_files` += `logging_setup.py`, `ws_relay.py`, `twilio_webhooks.py`, `security.py`; `test_files` += `tests/test_observability.py`; `verification_method` → test.
  - `US-019`: tick AC-3 and fill its coverage row. `implementation_status` stays partial (AC-4 is pending).
  - `CS-008`: mark changes 2-3 implemented (PLAN-006).
  - `CS-005`, `CS-006`, `CS-002`: one line each on the new events.
  - `design-traceability.md`: NFR-006 row and the note at about line 108 (ADR-017 implemented).
  - `traceability-matrix.md`: NFR-006 row.
  - `architecture-overview.md`: NFR-006 row, the L4 assembly row, the SMS repudiation note (partly addressed: signature rejections and call close are now logged), and the ADR status paragraph.
  - `ADR-017`: `evidence` → implemented.
  - `CLAUDE.md`: observability bullet, test list and count, the "Still open" line.

## Open Decisions (recommended defaults)
- **D1: uvicorn's own logs stay plaintext.** uvicorn's loggers have their own handlers and do not propagate, and access lines contain `/api/calls/{sid}/...` paths. Default: do not reconfigure uvicorn. Document running with `--no-access-log` in CLAUDE.md's uvicorn command. Re-route uvicorn through `JsonFormatter` only if a log shipper needs one format.
- **D2: whether `/healthz` and `/readyz` appear in OpenAPI.** Default: leave them (zero code). Add `include_in_schema=False` only if the docs page is exposed publicly.
- **D3: logging on readiness failure.** Default: no log, because probe polling would spam and the 503 is the signal. Add `event=readiness_failed error_class=` at WARNING if operators want a log-side record.
- **D4: adding `call_ref` to the existing `end_call_failed` / `alert_failed` lines.** Default: no. The orchestrator asked to keep the fields and diffs minimal, and the new `call_closed` line already carries `call_ref` for correlation.

## New Requirements (if any)
None. NFR-006 item 3 (metrics) stays deferred under ADR-017 and needs no new document.
