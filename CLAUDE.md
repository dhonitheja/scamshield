# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

ScamShield: Twilio ConversationRelay voice agent that screens inbound calls for a senior before any transfer is allowed. `IDEA.md` is the authoritative spec (rules, risk bands, milestones, target layout).

## Commands

Python 3.11+. A venv lives at `.venv` (Windows: `.venv\Scripts\python`).

```sh
python -m pip install -r requirements.txt          # runtime only; use requirements-dev.txt for dev (pytest, ruff, mypy)
python -m pip install -r requirements-dev.txt -c constraints.txt   # pinned; CI uses the same constraints
ruff check .
ruff format .                                         # CI runs `ruff format --check .`
mypy                                                  # non-strict, backend/app
python -m pytest -q                                   # full suite (no network, no real Redis)
python -m pytest -q --cov                             # coverage gate 80% on backend/app
python -m pytest tests/test_state_machine.py -q       # one file
python -m pytest tests/test_ws_relay.py -k interrupt  # one test by name
docker compose up -d redis                            # local Redis 7.4 (compose.yaml, loopback, no persistence)
docker compose up --build                             # whole stack: redis + backend :8000 + dashboard :3000 (reads .env)
docker build -t scamshield-backend .                # backend image (non-root, PORT env, HEALTHCHECK on /readyz)
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-access-log --env-file .env   # access logs are plaintext and include /api/calls/{sid}
cd dashboard; npm install; npm run dev    # also: npm run build / npm start (port 3000) / npm test (vitest)
```

Env vars: `PUBLIC_BASE_URL` (public HTTPS origin, no path), `TWILIO_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, optional `ANTHROPIC_CLASSIFIER_MODEL` (falls back to `ANTHROPIC_MODEL`), `REDIS_URL` (default `redis://localhost:6379/0`).

Milestone 3 vars: `TWILIO_ACCOUNT_SID`, `TWILIO_PHONE_NUMBER`, `CAREGIVER_PHONE_NUMBER` (only accepted inbound SMS sender; unset = alerts skipped), `SENIOR_PHONE_NUMBER` (transfer `<Dial>` target), `DASHBOARD_TOKEN` (bearer for `/api/*`; unset = 401, fail-closed), `ROSE_DURATION_SECONDS` (default 60, hard cap), `DISCONNECT_DELAY_SECONDS` (default 45, valid 5-300; invalid value fails at import), `CALL_STATE_TTL_SECONDS` (default 86400, must be > 600; invalid value fails at import). Dashboard side: `BACKEND_ORIGIN` (`next.config.mjs` rewrites `/api/*` to it, default `http://127.0.0.1:8000`).

Ruff (lint + format, line length 120) and non-strict mypy on `backend/app` are configured in `pyproject.toml`; CI (`.github/workflows/ci.yml`: Python 3.11 + 3.13, coverage, dashboard build) runs them. `.env.example` lists every env var (the app does not load it; `tests/test_env_example.py` keeps it complete). The dashboard (Next.js 16, plain JS) is checked by `npm run lint` (ESLint) and `npm run typecheck` (`tsc --noEmit`, checkJs, non-strict); its tests run with `npm test` (vitest, jsdom).

## Architecture

Call flow: Twilio `POST /twilio/voice` → TwiML `<Connect><ConversationRelay url=wss://…/ws/relay>` → Twilio opens the signed WebSocket → `ws_relay.relay` runs the per-call loop.

- `config.py`: `public_origin()` / `relay_url()` derive every URL from `PUBLIC_BASE_URL`. Forwarded host headers are deliberately ignored; signature validation and TwiML both use this origin.
- `security.py`: Twilio signature checks for form webhooks (`require_twilio_form`, a router dependency) and the WS upgrade (tries wss/https with and without a trailing slash). `redact()` masks digit runs (SSN, cards, 4–8 digit OTPs), runs of 4+ spoken or comma-separated digits ("four one one one"), phone formats and emails before caller text enters LLM history. Caller turns are whitespace-collapsed then redacted once at ingress (`clean = clean_prompt(prompt)` in `ws_relay`), so a digit group split by a double space, tab or newline is still masked. The classifier, `verify`, history and the dashboard all see the same masked text (ADR-015).
- `ws_relay.py`: one `Conversation` per socket. For each final `prompt`, it calls `machine.begin_turn`, starts `assess()` (classifier + `apply_classification`) as a task, and starts `screened_answer`, which **awaits the assessment before speaking**. The verified state picks the reply: CONTAINMENT → fixed `CONTAIN` line, REVIEW → fixed `CLARIFY` line, SCREENING → streamed screener LLM reply, failed assessment → `FALLBACK`. `interrupt` cancels the reply and trims history to the spoken prefix. A single reader task and at most one reply task exist per socket. Silence handling: one reprompt, then `{"type":"end"}`. High-risk disconnect (FR-015): the 0.25 s control poll arms a relay-local `disconnect_deadline` while the persisted state is CONTAINMENT and Rose is off; `end_call(..., reason=)` is the single hangup path for disconnect and Rose expiry (waits ≤5 s for alerts, `close_message(unless_rose=...)`, end frame, `update_call`). Relay `finally` awaits alerts before closing so an Urgent claim isn't lost. Transfer window: a final caller prompt while the state is APPROVED_TRANSFER is skipped (`begin_turn` raises `TransferInFlight`, a `ValueError` subclass decided inside its transaction; any other `ValueError` closes 1008) (no reply, no error) so Twilio can swap in the `<Dial>`, bounded by `TRANSFER_GRACE_SECONDS` (10) before the 1008 close; that speech is not assessed or transcribed.
- `classifier.py`: the LLM only extracts `{category, turn_id, quote}` signals via `messages.parse` with a strict Pydantic schema. `verify()` drops any quote that isn't a normalized substring of the cited caller turn, and rejects results whose turn or `POLICY_VERSION` (`scamshield-v2`) doesn't match. Weights and `risk_score` (dedup by category, capped at 100) are code, not model output.
- `state_machine.py`: Redis-backed `CallStateMachine`. Every transition runs through `_update` (WATCH/MULTI optimistic transaction on a state key and an approval-token key, hashed call SID as the hash tag). Main invariants:
  - `turn_id` / `assessed_turn` reject stale or out-of-order classifier results. A reconnect (`attach` with a new `relay_id`) bumps `turn_id` to supersede in-flight work.
  - `peak_risk >= 70` → CONTAINMENT permanently; approval can't be issued or redeemed.
  - Approval tokens are single-use, stored only as a SHA-256 digest with a Redis TTL (1–300 s), and only redeemable when `authenticated=True`. Caller ID never confers authority.
  - `claim_alert` allows at most one `Review` and one `Urgent` SMS per call.
- `personas.py`: greeting (discloses an automated assistant), screener system prompt and `ROSE_PROMPT`. The screener has no transfer or hangup power, and that is by design.
- Rose mode: `state_machine.set_rose` persists an enabled flag and deadline (capped at 10 min). The `ws_relay` loop enforces the deadline against the persisted state, and replies use `ROSE_PROMPT` while `rose_active`.
- `twilio_webhooks.py` SMS/transfer flow: `notify_risk` → `claim_alert` rate limit → SMS to `CAREGIVER_PHONE_NUMBER`. Codes are call-bound with a TTL under `scamshield:sms:` and `scamshield:hangup:`. Inbound `/twilio/sms` accepts only `HANGUP <code>` and `APPROVE <code> <token>` (trailing `.!?,` stripped, since alerts end each command with a period). Transfers are a Twilio REST call update with `<Dial>` to `SENIOR_PHONE_NUMBER`. Blocking Twilio client calls run via `asyncio.to_thread`.
- Twilio REST failures (NFR-003, ADR-014): every REST call goes through `twilio_webhooks.twilio_call(fn, ..., attempts=)` (`to_thread`, `TwilioHttpClient(timeout=4)`, 0.5 s backoff, raises `TwilioCallError` without chaining; logs error class + `http_status` only). Hangup and relay `end_call` get 2 attempts after state is closed; transfer gets 1 (credential stays consumed → dashboard 502, `/twilio/sms` empty TwiML, and `cancel_transfer` reverts APPROVED_TRANSFER to SCREENING/REVIEW so the caregiver can retry; a read timeout after Twilio applied the `<Dial>` could dial twice on a quick retry). A failed alert send calls `release_alert` so a later turn can retry. Unconfigured SMS channel → 403.
- Anthropic: one process-wide `AsyncAnthropic(max_retries=0)` (`classifier.anthropic_client`, cached) serves the screener stream and the classifier (`with_options(timeout=8.0)`), so turns reuse pooled connections. System prompts are under the 512-token cache minimum, so prompt caching is not used. Tests patch `anthropic_client` in both modules.
- Resource bounds (NFR-004, ADR-016): `main.py` lifespan creates one shared Redis client (`state_machine.shared_redis`); `from_env()` returns a machine with `owns_client=False`, so call sites use `machine.aclose()`, which never closes the shared pool (`from_url` clients close every pooled connection on `aclose`). Every state write sets `ex=CALL_STATE_TTL_SECONDS`. `_update` makes at most 10 jittered WATCH attempts, then raises `StateContention` (a `RedisError`): dashboard 503 + `Retry-After`, `/sms` empty TwiML, hangup still sent, relay 1011, assessment FALLBACK. `ws_relay` caps: prompt pre-sliced to 2000 chars (the token cut at the slice is dropped), whitespace-collapsed, redacted, then cut to 1000 chars (`clean_prompt`), 20 caller turns (oldest dropped, evidence kept in state), 40 history messages (trimmed only above the cap).
- `/twilio/status` (FR-014): on an exact terminal `CallStatus` it calls `close_message(sid, external=True)`, which closes the state, detaches `relay_id` (the live relay exits on its next poll) and returns `None` if already closed, so exactly one closing event is published. Unknown SIDs create no state. `publish_call`/`STREAM` live in `events.py` (a leaf module; `dashboard_api` re-exports them) to avoid an import cycle.
- Observability (NFR-006, ADR-017): `logging_setup.py` `configure()` runs at import of `main` and installs a JSON root handler (`backend.app` at INFO, root level untouched); `twilio.http_client` stays pinned to WARNING at import of `twilio_webhooks` (PLAN-004), not by `configure()`. `JsonFormatter` parses `event=... key=value` messages (values without spaces) into fields, redacts values (except an 8-hex `call_ref`) and free text (500-char cap), logs exceptions as `error_class` only, and identifies calls by `call_ref(sid)` (sha256[:8]). Events: `signature_rejected` (`channel=form|ws`), `call_attached`, `call_closed` (`reason=disconnect|rose_expired|relay_exit|hangup|status_callback`), `assessment_failed`. uvicorn logs are not JSON. `main.py` also serves unauthenticated `GET /healthz` (`{"status":"ok"}`) and `GET /readyz` (Redis PING, 1 s bound; 200 `ready` or 503 `redis_unreachable`).
- `dashboard_api.py`: router-level `require_dashboard` (bearer `DASHBOARD_TOKEN`). `publish_call` redacts, then `XADD`s to Redis stream `scamshield:dashboard:events` (capped 2000). The SSE endpoint resumes via `Last-Event-ID` and sends a 15 s heartbeat. It also has transfer/hangup/rose control POSTs under `/api/calls/{sid}/`; the transfer token request and `transfer_call` also publish the resulting snapshot (AWAITING_APPROVAL, APPROVED_TRANSFER, or the reverted state after a failure).
- `dashboard/`: `app/page.js` reads SSE with `fetch` streaming and an `Authorization: Bearer` header, because `EventSource` can't send headers. `next.config.mjs` keeps `compress: false`, since gzip buffers the proxied SSE stream and browsers get no live updates. For a contained call it shows a static note that the call auto-ends (FR-015) unless Rose is started.

## Non-negotiable rules (from IDEA.md §4)

- LLMs never transfer, hang up, or choose destinations. All call control lives in deterministic code and the state machine.
- Every transfer needs an authenticated, single-use, short-lived caregiver token bound to the `callSid`, even for allowlisted numbers.
- SMS termination keyword is `HANGUP <call-code>`. Never use `END`/`STOP`/`CANCEL`, because those are carrier opt-out words.
- Recording stays off by default. Redact PII/OTPs before storage, logs, SMS, or SSE.
- Containment agent (the old Grandma Rose, retired in ADR-022): neutral, no persona, 60 s hard max, enforced in code.

## ScamShield 2.0 plan (kinship, telephony, liveness, sandbox built; Whisper partial)

`IDEA.md` §0 and §6-11 (revised Dec 18, 2026) are the 2.0 plan; they win over §1-5 where they conflict. Built (Dec 18): kinship handshake, safe word, STIR/Lookup signals, neutral `CONTAIN` line (`state_machine.adjust/record_kinship`, `ws_relay` dtmf, `PUT /api/safeword`, `LOOKUP_ENABLED`). Built Dec 19: liveness phrase (`ws_relay.new_phrase`/`liveness_passed`, off in tests via `tests/conftest.py`), dashboard safe-word form, whisper policy, press-9 handler. Judge sandbox built (`sandbox.py`, ADR-025; off unless `SANDBOX_ENABLED=1`, operator allowlist `SANDBOX_ALLOWLIST`). Whisper bridge built Dec 19 behind `WHISPER_BRIDGE=1` (`whisper_bridge.py`, ADR-027) but NOT proven live: the ADR-020 coach-leg spike is still owed; describe it as built-unproven. Caller-name signal built Dec 20 (`ws_relay.claimed_name`/`name_signal`, `twilio_webhooks.caller_name_digests`; FR-016.4, needs `LOOKUP_ENABLED=1`). Fallback B built Dec 20 (ADR-020): `SENIOR_TRANSFER_SMS=1` senior text on cold transfer, dashboard Contain (`POST /api/calls/{sid}/contain`) → `twilio_webhooks.contain_bridged`.

- Guardian Whisper: approved calls bridge into a Twilio Conference; an AI coach leg whispers to the senior only; senior presses 9 to hand the caller to a containment agent. Day-1 open question: how the coach leg gets audio in (must be a leg connected to ConversationRelay); fallback by Dec 24.
- Grandma Rose is retired (ADR-022): the containment agent is neutral, has no persona, and ends within 60 s (`CONTAINMENT_MAX_SECONDS`). Internal `rose_*` names remain; the whisper policy is built (`whisper.py`), the bridge and press-9 are built behind `WHISPER_BRIDGE=1` but unproven live (ADR-027).
- Kinship handshake: SMS YES/IMPOSTOR to the relative, keypad safe word (salted hash, never seen by the LLM or logs), liveness phrase via `secrets`. No reply = unverified, not impostor.
- New scorer signals (fixed weights, never block alone): STIR/SHAKEN +15, non-fixed VoIP +10, name mismatch +10, IMPOSTOR +50, failed challenge +25, YES+passed -40.
- Judge sandbox: one call per number per hour, 3 min cap, outbound only to allowlisted numbers.
- Redaction gaps (spoken digits, slash-separated numbers) closed in Phase 1 (ADR-019).
- Deadline Jan 25, 2027 5 PM PT; aim Jan 23. Verify all loss statistics and Twilio facts at the source before using them.

## Status vs spec

Built: webhooks, relay, classifier, state machine, redaction, `dashboard_api.py`, the `dashboard/` app, SMS alerts and inbound commands, transfers, and Rose mode. Known gaps: `redact()` masks any run worth 4+ digits (digits, spoken words, "double five", tens words, slash/dot/comma separators, zero-width chars; ADR-019) but not number words like "hundred"/"thousand"; a HANGUP code for an already-closed call still sends the Twilio hangup to its own call (ADR-014 recovery path); SMS evidence can carry up to 120 chars of caller text, including fake "Reply APPROVE" wording (no authority, since commands need hashed call-bound codes).

## Tests

Files: `test_resource_bounds`, `test_twilio_failures`, `test_status_callback`, `test_disconnect`, `test_classifier`, `test_state_machine`, `test_ws_relay`, `test_twilio_webhooks`, `test_dashboard_api`, `test_rose_mode`, `test_adversarial`, `test_observability`, `test_env_example`. The full suite is currently 361 passing (`test_whisper_bridge` covers the flagged conference bridge; `test_telephony_signals` covers the caller-name signal; `test_fallback_b` covers the senior text and dashboard Contain) (`test_disconnect` covers FR-015 auto-disconnect; `test_ws_relay` covers the transfer window; `test_twilio_failures` covers the transfer revert), plus 12 dashboard tests (`dashboard/tests/caregiver-actions.test.jsx`, `next-config.test.js`; `cd dashboard; npm test`, run in CI). The backend suite against a real Redis is not in CI. Requirements (FR/NFR/US, traceability matrix) live in `docs/requirements/`.

The tests use `fakeredis.aioredis.FakeRedis`, `asyncio.run` inside sync tests (pytest-asyncio isn't used), and `fastapi.testclient.TestClient`. Relay tests monkeypatch `CallStateMachine.from_env`, `ws_relay.classify_turn`, and `ws_relay.stream_reply`, and sign requests with `RequestValidator(TOKEN).compute_signature`. Follow that pattern rather than hitting Anthropic, Twilio, or Redis.

## Multi-agent tooling (not part of the app)

`parallel_team.py` runs Gemini CLI, Claude Code and Codex in parallel git worktrees (`../wt-<agent>`, branches `team/<agent>`), merges them into the current branch, and gates on `pytest` (a failure resets hard to the baseline). `team_mcp.py` is the coordinator MCP server (`127.0.0.1:8765/mcp`, SQLite `team_state.db`) wired in `.mcp.json`. Inside a team worktree, do not push, merge, or switch branches. `build_spec.py` generates the `.docx` spec.
