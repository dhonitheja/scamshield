---
id: "ARCH-001"
title: "Architecture Overview"
type: "architecture"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "architecture-author-agent"
references_adrs: ["ADR-001", "ADR-002", "ADR-003", "ADR-004", "ADR-005", "ADR-006", "ADR-007", "ADR-008", "ADR-009", "ADR-010", "ADR-011", "ADR-012", "ADR-013", "ADR-014", "ADR-015", "ADR-016", "ADR-017", "ADR-018"]
---

# Architecture Overview (ScamShield 0.2.0)

This document describes the design structure of the backend (`backend/app/`, 971 lines per `wc -l`, 9 modules plus an empty-ish `__init__.py`) and the Next.js dashboard. For product behavior, the demo runbook and wire formats, see [../ARCHITECTURE.md](../ARCHITECTURE.md) and [../API.md](../API.md). Call sequencing is in [data-flow.md](data-flow.md) (ARCH-002).

Status legend: **BUILT** = in the code today; **PLANNED** = specified by a requirement or an accepted ADR, not in the code. All line anchors were checked against the code on 2026-12-11.

| Item | Status |
|------|--------|
| Webhooks, relay, classifier, state machine, SMS, transfer, Rose, dashboard API/UI | BUILT (ADR-001..011, retroactive) |
| FR-014 status callback reconciliation (`status()` closes known calls on terminal statuses) | BUILT (ADR-013, PLAN-003) |
| FR-015 automatic high-risk disconnect | BUILT (ADR-012 Option B, PLAN-001) |
| NFR-002 item 6 classifier receives redacted turns | IMPLEMENTED in PLAN-002 (ADR-015); `ws_relay.py `relay` (`clean_prompt`)` stores `clean = clean_prompt(prompt)`, `POLICY_VERSION = "scamshield-v2"` |
| NFR-003 items 6-7 Twilio REST failure handling, alert loss | IMPLEMENTED in PLAN-004 (ADR-014); known gap: an Urgent SMS whose send failed is lost if the caller goes silent before another assessed turn |
| NFR-004 items 4-8 shared Redis client, state TTL, history/prompt bounds, WATCH retry limit | IMPLEMENTED in PLAN-005 (ADR-016): lifespan-owned shared client, `CALL_STATE_TTL_SECONDS` (86400), `MAX_WATCH_RETRIES = 10` with `StateContention(RedisError)`, caps 1000 chars / 20 turns / 40 messages; known gaps in NFR-004 |
| NFR-006 items 1-2 health endpoint, structured logs | IMPLEMENTED in PLAN-006 (ADR-017): `logging_setup.py` JSON logs with `call_ref`, `GET /healthz`, `GET /readyz` (1 s Redis PING); known gaps in NFR-006 (uvicorn logs not JSON, run with `--no-access-log`); item 3 metrics deferred, not covered by ADR-017 |
| NFR-007 item 5 lint, types, CI, `.env.example` | IMPLEMENTED in PLAN-007 (ADR-018): `pyproject.toml`, Ruff, mypy, `.github/workflows/ci.yml` (3.11 + 3.13), coverage gate 80 |
| NFR-007 item 6 extra adversarial tests | IMPLEMENTED in PLAN-008: real-SDK injection path, expired/other-call HANGUP, Review/Urgent SMS redaction; Rose idle cutoff already covered; fixed a whitespace-split redaction leak (`clean_prompt`, `notify_risk`); known gaps: comma/slash-separated and spoken digits |

## 1. Component Diagram

```
                    PSTN caller
                        |
                        v
                 +-------------+   signed HTTP form      +-------------------+
                 |   Twilio    |------------------------>| main.py (FastAPI) |
                 | Voice/SMS/  |   signed WS upgrade     |  3 routers        |
                 | ConvRelay   |<----------------------->|                   |
                 +-------------+                         +---------+---------+
                    ^   ^  (REST: calls().update,                  |
                    |   |   messages.create via to_thread)         |
   caregiver SMS ---+   +--------------------+                     |
                                              |   +----------------+-----------------+
                                              |   |                |                 |
                                   +----------+---+--+   +---------v------+  +-------v-------+
                                   | twilio_webhooks |   |  ws_relay.py   |  | dashboard_api |
                                   | /twilio/*       |   |  /ws/relay     |  | /api/*        |
                                   +--+----+----+----+   +-+--+--+--+--+--+  +--+----+---+---+
                                      |    |    |          |  |  |  |  |       |    |   |
                  config.py <---------+    |    |  +-------+  |  |  |  +-----+ |    |   |
                  (public_origin,          |    |  |  +-------+  |  |        |  |    |   |
                   relay_url)              |    |  |  |  +-------+  |        |  |    |   |
                                           v    v  v  v  v          v        v  v    v   v
                                       security.py  classifier.py  personas.py  state_machine.py
                                       (signatures, (LLM extract,   (prompts,    (Redis WATCH/MULTI,
                                        redact,      verify, risk)   greeting)    CallSnapshot)
                                        bearer)           ^                            |
                                                          +----------------------------+
                                                          (state_machine imports classifier)

 External dependencies
   Anthropic API   <-- classifier.classify_turn (messages.parse, 8 s, max_retries=0)
                   <-- ws_relay.stream_reply   (messages.stream, max_tokens=120, max_retries=0)
   events.py       <-- ws_relay, dashboard_api, twilio_webhooks (publish_call, STREAM; imports only security)
   logging_setup.py <-- main (configure), ws_relay, twilio_webhooks (call_ref; imports only security)
   Twilio REST     <-- twilio_webhooks.send_sms / update_call (twilio.rest.Client)
   Redis           <-- state_machine (state, approval), twilio_webhooks (sms code keys),
                       dashboard_api (hangup keys, stream scamshield:dashboard:events)
   Browser (Next.js dashboard/) --> /api/* via next.config.mjs rewrite (BACKEND_ORIGIN)
```

Import edges, verified from the `import` statements:

| Module | Imports (internal) |
|--------|--------------------|
| `main` | `dashboard_api`, `twilio_webhooks`, `ws_relay` (`main.py:3`) |
| `ws_relay` | `classifier`, `dashboard_api.publish_call`, `personas`, `twilio_webhooks.{notify_risk, update_call}`, `security`, `state_machine` (`ws_relay.py:16-21`) |
| `dashboard_api` | `twilio_webhooks`, `security`, `state_machine` (`dashboard_api.py:13-15`) |
| `twilio_webhooks` | `config`, `security`, `state_machine` (`twilio_webhooks.py:11-13`) |
| `security` | `config` (`security.py:10`) |
| `state_machine` | `classifier` (`state_machine.py:14`) |
| `classifier`, `config`, `personas` | none (leaves) |

Constraint: `twilio_webhooks` cannot import `dashboard_api` (a cycle, because `dashboard_api` imports `twilio_webhooks`). FR-014 needs to publish dashboard events from the status callback, so ADR-013 moves `publish_call` and `STREAM` to a neutral module (`events.py`, BUILT in PLAN-003) and keeps re-exports, because tests reference `dashboard_api.STREAM` and `dashboard_api.stream_events`.

## 2. Layer Architecture

Dependencies point strictly downward; there are no cycles today.

| Layer | Modules | Responsibility |
|-------|---------|----------------|
| L4 Assembly | `main.py` | Mounts routers. `lifespan` owns the shared Redis client (PLAN-005, NFR-004 item 4). `configure()` sets up JSON logging at import and `healthz`/`readyz` are mounted on `app` (NFR-006 items 1-2, PLAN-006). |
| L3 Transport / session | `ws_relay.py` (relay loop, `Conversation`), `dashboard_api.py` (REST, SSE), `twilio_webhooks.py` (voice, status, SMS, transfer, hangup, alerts) | Protocol handling, concurrency, outbound Twilio and Anthropic calls. |
| L2 Domain | `state_machine.py` (`CallStateMachine`, `CallSnapshot`, `CallState`) | All routing authority: turn ordering, bands, approval, alerts, Rose, closure (ADR-001, ADR-002). |
| L1 Policy / extraction | `classifier.py` (categories, weights, verify, `risk_score`), `personas.py` | Evidence extraction and fixed text. Weights are code (ADR-004, ADR-005). |
| L0 Utilities | `config.py`, `security.py`, `logging_setup.py` | Origin derivation, signature checks, bearer check, redaction (ADR-010, ADR-011); JSON log formatter and `call_ref` (ADR-017). |
| Presentation | `dashboard/` (Next.js, `app/page.js`) | Reads SSE via `fetch` + Bearer; calls `/api/*` controls (ADR-009). |

Layer exceptions to note: `ws_relay` (L3) reaches into `twilio_webhooks` (L3) for `notify_risk` and `update_call`; `publish_call` now comes from the leaf `events.py` (extracted in PLAN-003 per ADR-013, which removed the `ws_relay` -> `dashboard_api` sibling edge and lets `twilio_webhooks` publish without a cycle). `security` (L0) is a layer-clean utility used by L3 and by the L0 leaves `events.py` and `logging_setup.py`.

## 3. Caching / State Architecture

There is no cache and no memoization. All shared state lives in Redis; per-connection state lives in the relay coroutine.

**Redis schema** (all keys built in code):

| Key | Value | TTL | Written at |
|-----|-------|-----|------------|
| `scamshield:{sha256(sid)}:state` | `CallSnapshot` JSON | `CALL_STATE_TTL_SECONDS` (default 86400, > 600), `ex=` on every write (NFR-004 item 5, PLAN-005) | `state_machine.py` `_update` |
| `scamshield:{sha256(sid)}:approval` | SHA-256 digest of approval token | `token_ttl`, 1-300 s, default 120 | `state_machine.py:69,195` |
| `scamshield:sms:<sha256(code)>` | call SID | `token_ttl` | `twilio_webhooks.py` `code_key`, `notify_risk` |
| `scamshield:hangup:<sha256(sid\0token)>` | `"1"` | `token_ttl` | `dashboard_api.py:90-92,105` |
| `scamshield:dashboard:events` (stream) | JSON event (redacted) | `maxlen=2000` approximate, shared by all calls | `dashboard_api.py:18,42` |

`CallSnapshot` fields (`state_machine.py:27-38`): `state`, `current_risk`, `peak_risk`, `turn_id`, `assessed_turn`, `review_alert_claimed`, `urgent_alert_claimed`, `evidence` (category to latest cited turn), `relay_id`, `rose_started_at`, `rose_deadline`. `CallSnapshot(**json.loads(raw))` (`state_machine.py:77`) means a new field needs a default and an unknown field crashes an older reader, which matters for rolling deploys (ADR-012 Option A and ADR-016 may touch this schema; ADR-014 does not, because `release_alert` reuses the `*_alert_claimed` fields. All three belong to the same `state_machine.py` change set).

**Transaction model** (`_update`, `state_machine.py `_update``, ADR-002):

1. Key tag is `sha256(call_sid)`, so the state and approval keys share a Redis Cluster hash tag.
2. Loop: `WATCH state, approval` then `MGET`; unknown SID raises `KeyError` unless `create=True`.
3. Decode snapshot; if state is `AWAITING_APPROVAL` but the approval key has expired, fall back to `risk_state()` (`:80-81`).
4. `MULTI`, run the pure transition (it may queue `DELETE`/`SET` on the approval key), then an unconditional `SET` of the snapshot, then `EXEC`.
5. `WatchError` retries at most `MAX_WATCH_RETRIES = 10` times with U(0, 10 ms) jitter, then `StateContention(RedisError)` is raised and nothing is committed (NFR-004 item 8, PLAN-005).

Properties that follow: every public method is one atomic read-modify-write; stale classifier results are dropped inside the transaction (`_apply`, `:170-185`, via `turn_id != s.turn_id or turn_id <= s.assessed_turn`); `snapshot()` is also a write transaction (`:94-95`), so the relay's 0.25 s control poll costs about 4 writes per second per call and contends on WATCH (ADR-016 considers a read-only path).

**In-process state** (per WebSocket, `ws_relay.py` `Conversation`/`relay`): `Conversation.history` (redacted, includes the in-flight playback entry), `caller_turns` (redacted prompts since PLAN-002, NFR-002 item 6; capped at `MAX_CALLER_TURNS = 20`, prompts at 1000 chars redacted first; history capped at 40 by `Conversation.trim`: NFR-004 items 6-7), `alerts` set of fire-and-forget tasks, `relay_id` (uuid4). One `CallStateMachine` per socket and per HTTP request (`CallStateMachine.from_env()`, `dashboard_api.get_machine`, `twilio_webhooks.sms`/`status`), all sharing the one lifespan-owned Redis client (`owns_client=False`, so `aclose()` is a no-op for them; the lifespan closes its own client). NFR-004 item 4, ADR-016, PLAN-005.

## 4. Concurrency Model

Single event loop (uvicorn/FastAPI), no threads except `asyncio.to_thread` for blocking Twilio SDK calls (`twilio_webhooks.py `twilio_call``; `ws_relay.py:174`). Per WebSocket, at most:

- one **reader** task (`ws.receive_json`, `ws_relay.py:181-182`);
- one **reply** task (`Conversation.screened_answer`, `:234`);
- one **assessment** task (`assess`, `:230`), shielded inside the reply via `asyncio.shield(assessment)` (`:87`) so barge-in cancels playback but not verification;
- zero or more **alert** tasks (`deliver_alert`, `:115`), tracked in the `alerts` set and not cancelled.

The main loop multiplexes with `asyncio.wait(..., FIRST_COMPLETED)` and a computed wake time: the earliest of the 0.25 s control poll, the silence deadline (15 s, only while no reply is running) and the Rose deadline (`:183-190`). A new final prompt cancels the running reply and the previous assessment before starting new ones (`:224-226`). Ordering across relays is not by locks but by `turn_id`/`relay_id` checks inside the Redis transaction (ADR-002, ADR-003).

Timeouts: reply 12 s (`RESPONSE_SECONDS`, `:25,72`), assessment 12 s (`:109`) wrapping a classifier call bounded at 8 s (`classifier.py:79`), setup 15 s (`:145`), silence 15 s then an end frame (`:237-241`). The Twilio REST client carries a 4 s SDK timeout (`TwilioHttpClient`, `TWILIO_TIMEOUT_SECONDS`; requests applies it per connect and per read, not in total), because `asyncio.wait_for` cannot stop a worker thread; `ALERT_WAIT_SECONDS=5` stays the hard bound on close latency (ADR-014, PLAN-004).

**Former race (FIXED by PLAN-001).** Before PLAN-001, the relay `finally` block ran `close_message` first and gathered in-flight alert tasks afterwards. A `deliver_alert` task that has not yet reached `claim_alert` when the socket closes finds the call `MESSAGE_CLOSED` and `claim_alert` returns `False` (`state_machine.py:226-227`), so the Urgent or Review SMS is silently dropped. This is directly relevant to FR-015 AC-2 (the Urgent SMS must be claimed before the call is marked closed). Fixed: alerts are now awaited before `close_message`, bounded by `ALERT_WAIT_SECONDS=5`; a failed send is handled by `release_alert` (NFR-003.7, ADR-014, PLAN-004).

Related failure paths (FIXED by PLAN-004 / ADR-014; the pre-PLAN-004 behavior was): `transfer_call` consumes the token and sets `APPROVED_TRANSFER` before `update_call` (`twilio_webhooks.py:90-94`); `hangup_call` closes state before `update_call` (`:98-99`); `/twilio/sms` catches only `KeyError`/`ValueError` (`:123`), so a Twilio or config error returns 500 after the HANGUP code was already `GETDEL`'d (`:116`); `claim_alert` is consumed before the SMS send, so a send failure loses the alert (`:64`, `:85`). Now: every REST call goes through `twilio_call` (4 s timeout, class-only logs, `TwilioCallError`); hangup/`end_call` get 2 attempts with the state closed first; transfer gets 1 attempt, its credential stays consumed and the state stays `APPROVED_TRANSFER` (dashboard 502, SMS empty TwiML); a failed dashboard hangup returns 502 with the state closed; `/twilio/sms` returns 403 on an unconfigured channel and never 500s after a consumed code; `notify_risk` calls `release_alert` on a pre-delivery send failure. Open: a missing `SENIOR_PHONE_NUMBER` on the dashboard transfer is still a 500 (still open after PLAN-005).

## 5. Design Patterns

| Pattern | Where | ADR |
|---------|-------|-----|
| Deterministic state machine as sole authority | `CallState`, `CallStateMachine` (`state_machine.py:17-247`) | ADR-001 |
| Optimistic concurrency (WATCH/MULTI retry) with pure transition callbacks | `_update` (`:63-88`) | ADR-002 |
| Verify-before-speak gate (assessment awaited, fixed lines per state) | `screened_answer` (`ws_relay.py:85-97`), `assess` (`:107-121`) | ADR-003 |
| Validate-then-trust LLM output (strict schema, quote substring check, policy version) | `classifier.verify` (`classifier.py:49-59`) | ADR-004 |
| Rules in code, not model (weights, dedupe, cap, sticky peak) | `WEIGHTS`, `risk_score`, `_apply` | ADR-005 |
| Digest-only, single-use, expiring bearer credentials | `issue_approval`, `approve_transfer`, `code_key`, `hangup_key` | ADR-006 |
| Claim-before-send alert reservation | `claim_alert` (`:220-236`), `notify_risk` | ADR-007 |
| Persisted deadline enforced by polling | `set_rose` (`:97-120`), relay control poll (`ws_relay.py:161-180`) | ADR-008 |
| Event log replay (Redis stream, cursor resume, heartbeat) | `publish_call`, `stream_events` (`dashboard_api.py:29-56`) | ADR-009 |
| Router-level dependency guard | `require_twilio_form`, `require_dashboard` | ADR-010 |
| Redaction at every egress boundary | `security.redact` | ADR-011 |
| Generation counter for supersession | `turn_id` bump on `attach`; `relay_id` ownership (`:122-134`, `:136-144`) | ADR-002 |
| Shielded task + cancel helper | `asyncio.shield`, `cancel()` (`ws_relay.py:124-128`) | ADR-003 |
| Test seam | `CallStateMachine.from_env` monkeypatched; `fakeredis` | ADR-018 |

## 6. Trust Boundaries & Threats

STRIDE-lite per boundary. Only boundaries that exist in the code are listed. S/T/R/I/D/E = Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege. NFR/FR identifiers refer to `docs/requirements/`.

| Boundary | What crosses it (source ref) | Threats | Mitigation |
|----------|------------------------------|---------|------------|
| Twilio HTTP webhooks (`/twilio/voice`, `/status`, `/sms`) | Form-encoded POST, `X-Twilio-Signature` (`security.py:41-49`, router dependency `twilio_webhooks.py` `router`) | S, T, E | HMAC check over `PUBLIC_BASE_URL` + raw path + query + fields; forwarded headers ignored; fail-closed if `TWILIO_AUTH_TOKEN` unset (`security.py:34-38`); 415 on wrong content type. ADR-010, NFR-001, US-002. `/status` can now close any known call (PLAN-003); controls: HMAC, exact terminal-status match, no state created for unknown SIDs, close-only effect. Replay of a signed callback is an accepted risk. |
| Twilio WebSocket `/ws/relay` | Upgrade signature, JSON frames (`security.py:52-61`, `ws_relay.py:133,145-249`) | S, T, D | Signature checked before `accept`; setup frame within 15 s, strict type checks, 1008 on malformed frames; one reader task. Prompt length is bounded to 1000 chars (NFR-004 item 7, PLAN-005); frame size relies on uvicorn's default 16 MiB `--ws-max-size` (ACCEPTED RISK, only Twilio-signed peers reach the socket). Contention on the state gives close 1011. |
| Caller speech (untrusted text) | `voicePrompt` into history, classifier, SMS, SSE (`ws_relay.py` `relay`, `clean_prompt`) | T, I, E | Caller text has no authority: no LLM tools, routing only from code (ADR-001, `personas.py:13-20`); `redact()` before LLM history, SMS and SSE (`ws_relay.py` `clean_prompt`/`relay`, `twilio_webhooks.py` `notify_risk`, `dashboard_api.py:36,40`; ADR-011, NFR-002). The classifier receives only redacted turns (`ws_relay.py` `relay`; ADR-015, NFR-002 item 6, implemented in PLAN-002), so raw PII no longer reaches Anthropic. `clean_prompt` pre-slices the prompt to 2000 chars, drops the token cut by that slice, redacts, then truncates to 1000 chars, so a cut PII fragment is never stored (`test_pre_slice_cut_never_leaks_partial_pii`). KNOWN GAP (accepted): head-truncation lets a caller push a cue past 1000 chars within one utterance; no authority is granted by a low score and later turns are classified again. |
| Classifier LLM (Anthropic, outbound) | Caller turns out; structured signals in (`classifier.py:66-90`) | T, I, E, D | Strict Pydantic schema (`extra="forbid"`), exact-substring quote verification, policy and turn match, weights in code (ADR-004, ADR-005, US-004); 8 s timeout, `max_retries=0`, failure leaves the turn unassessed so approval is blocked (`ws_relay.py:119-121`, NFR-003). Quote verifies words, not category choice: ACCEPTED RISK, caregiver is the final authority. |
| Screener LLM (Anthropic, outbound) | History out; free text to TTS (`ws_relay.py:34-46,70-83`) | T, I, D | No tools, no call control (ADR-001); only used in SCREENING or Rose; `max_tokens=120`, 12 s bound, FALLBACK on failure (ADR-003, NFR-003). Output to TTS is unfiltered: ACCEPTED RISK, prompt forbids requesting credentials and the model cannot act. |
| Caregiver SMS (inbound) | `From`, `To`, `Body` commands (`twilio_webhooks.py` `sms`) | S, T, R, E | Twilio signature first; exact `From`/`To` match to configured numbers; only `HANGUP <10 hex>` and `APPROVE <10 hex> <token>` accepted (`:110-112`); code is call-bound, TTL'd, digest-keyed; HANGUP is `GETDEL` single-use; approval token redeemed with `authenticated=True` and compared with `hmac.compare_digest` (ADR-006, ADR-007, US-008, US-009). Repudiation: no audit log beyond the dashboard stream, partly mitigated by NFR-006 structured lifecycle logs (`call_closed`, `signature_rejected`; PLAN-006), still no per-command audit log. An unconfigured channel (unset or invalid `CAREGIVER_PHONE_NUMBER`/`TWILIO_PHONE_NUMBER`) returns 403 before any Redis access; a Twilio or config failure after a consumed code returns empty TwiML, never 500 (ADR-014, PLAN-004). `StateContention` gives empty TwiML: APPROVE never transfers, HANGUP still issues the Twilio hangup (PLAN-005). |
| Caregiver SMS (outbound) | Alert text with redacted evidence quote, code, approval token (`twilio_webhooks.py` `notify_risk`) | I, D | Quote redacted and cut to 120 chars (`:75`); at most one Review and one Urgent per call via `claim_alert` (ADR-007); sent only to configured `CAREGIVER_PHONE_NUMBER`. Token travels over SMS (carrier channel): ACCEPTED RISK, by design (trusted caregiver channel, 120 s TTL, single use). A pre-delivery send failure releases the band claim (`release_alert`, so a later assessed turn re-sends); a duplicate SMS after an ambiguous timeout is an ACCEPTED RISK (ADR-014). Known gap: an Urgent SMS whose send failed is lost if the caller goes silent before another assessed turn. |
| Dashboard REST/SSE | Bearer token, `/api/*` controls, `Last-Event-ID` (`security.py:25-31`, `dashboard_api.py:17,59-131`) | S, T, E, I | Router-level bearer check, `hmac.compare_digest`, 401 when `DASHBOARD_TOKEN` unset (US-014); `Literal`/`StrictBool` request models; cursor regex-validated (`:61`); transfer and hangup need a single-use TTL'd credential from `/token` (ADR-006); Rose gated to containment (`state_machine.py:105`); stream contains redacted text only (ADR-009, ADR-011). State contention returns 503 with `Retry-After: 1` (nothing committed); a dashboard hangup under contention still ends the call and returns 204 (PLAN-005). SSE holds one pooled connection per stream on the shared client (`socket_timeout` unset). No CORS, same-origin Next rewrite; no rate limiting on `/api/*`: ACCEPTED RISK for a single-caregiver demo. |
| Twilio REST (outbound) | `calls(sid).update(twiml\|status)`, `messages.create` (`twilio_webhooks.py` `client`/`twilio_call`) | T, D, E | Destination comes only from `SENIOR_PHONE_NUMBER`, validated as E.164 (`:31-35,88-94`); never from caller or model (ADR-001). SDK timeout 4 s (`TwilioHttpClient`), one wrapper `twilio_call`, terminal ops 2 attempts fail-closed, transfer 1 attempt (never retried: it could dial twice), class-only error logs and the `twilio.http_client` logger pinned to WARNING (ADR-014, PLAN-004). |
| Redis | State, digests, SMS and hangup keys, event stream (`state_machine.py`, `dashboard_api.py`) | T, I, D, E | Treated as trusted infrastructure; credentials stored as SHA-256 digests only; stream and snapshots hold redacted or categorical data (ADR-006, ADR-011). One shared lifespan client, state TTL and a bounded WATCH loop are implemented (NFR-004 items 4, 5, 8, PLAN-005). No auth or TLS configured in code: ACCEPTED RISK for the demo. No TTL sweep: keys written before the deploy get a TTL on their next write. |
| Environment / config | `PUBLIC_BASE_URL`, tokens, phone numbers, `ROSE_DURATION_SECONDS` (`config.py:5-16`, `state_machine.py:98`) | T, E | Origin validated as bare HTTPS (`config.py:9-11`); token TTL 1-300 (`state_machine.py:54`); `CALL_STATE_TTL_SECONDS` integer > 600, invalid value fails at import (PLAN-005); Rose capped at 600 s regardless of env (`:112`; ADR-008, US-011). Missing phone env on the SMS channel now returns 403 (ADR-014, PLAN-004); a missing `SENIOR_PHONE_NUMBER` on the dashboard transfer is still a 500 (still open after PLAN-005). |
| Dashboard to backend proxy | Bearer token and `/api/*` traffic through the Next rewrite to `BACKEND_ORIGIN`, default `http://127.0.0.1:8000` (`dashboard/next.config.mjs:1-7`) | I, S | Safe on loopback. If the backend is not on loopback, the bearer token crosses the Next proxy in plaintext. Mitigation: require an https `BACKEND_ORIGIN` or co-locate on loopback. ACCEPTED RISK for local/hackathon deployments. |
| Third-party dependencies | `anthropic`, `twilio`, `redis`, `fastapi`, `pydantic`, `uvicorn`, `python-multipart`, `httpx`, `next`, `react` (`requirements.txt`, `dashboard/package.json`; DI-004/DI-005) | T | Ranges declared (NFR-007 item 3); CI runs lint, types and tests (PLAN-007, ADR-018); no dependency scanning yet. |
| Child processes / IPC | None in the application. `parallel_team.py` and `team_mcp.py` are development tooling outside the service. | n/a | Out of scope for the runtime threat model. |

### Highest-priority open threats

1. FIXED by PLAN-001: lost Urgent alert on close (race above). Alerts are awaited before `close_message`, bounded by `ALERT_WAIT_SECONDS=5`; a failed send now releases the claim (PLAN-004); residual: Urgent lost if the caller goes silent before another assessed turn (NFR-003).
2. FIXED by PLAN-002: raw caller PII is no longer sent to the classifier provider; turns are redacted at ingress (NFR-002 item 6, ADR-015). Residual risk: regex redaction is heuristic (NFR-002 item 7).
3. FIXED by PLAN-005: `caller_turns`, history, prompt length and the WATCH loop are bounded, the Redis client is shared and call state has a TTL (NFR-004, ADR-016). Residuals: head-truncation gap, frame size via uvicorn default, no TTL sweep (see NFR-004 known gaps).
4. FIXED by PLAN-001: high-risk caller no longer stays on the line; FR-015 disconnects after `DISCONNECT_DELAY_SECONDS` (ADR-012). A failed Twilio update gets 2 attempts and the state stays closed; a failed send releases the claim (PLAN-004); residual: Urgent lost if the caller goes silent before another assessed turn (NFR-003).

## 7. Decision Notes

ADR-001..ADR-011 record decisions already in the code (retroactive). ADR-012..ADR-018 are ACCEPTED (user sign-off 2026-12-11); ADR-012 (PLAN-001), ADR-013 (PLAN-003) and ADR-014 (PLAN-004) are implemented so far; ADR-015 is implemented (PLAN-002); ADR-016 is implemented (PLAN-005); ADR-017 is implemented (PLAN-006); ADR-018 is implemented (PLAN-007).

**ADR-012 (FR-015 disconnect) is decided as Option B, a relay-local timer, and is implemented in PLAN-001.** `DISCONNECT_DELAY_SECONDS` defaults to 45 (valid 5-300; invalid values raise). Rose can only be started from the dashboard and only in CONTAINMENT, so the delay is the caregiver's window. A reattach or Rose off arms a fresh delay. `close_message` has an `unless_rose` guard for the disconnect path only; Rose expiry always closes. `end_call` is shared by Rose expiry and the disconnect, awaits alert tasks (bounded by `ALERT_WAIT_SECONDS=5`) before `close_message`, and wraps `update_call` in try/except. The trade-off accepted with Option B is no dashboard countdown and a delay that resets on each reconnect.
