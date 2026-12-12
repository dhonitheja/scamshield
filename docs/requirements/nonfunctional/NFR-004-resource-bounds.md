---
id: "NFR-004"
title: "Resource bounds: Redis lifecycle, state TTL, bounded history and input"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/state_machine.py", "backend/app/ws_relay.py", "backend/app/main.py", "backend/app/dashboard_api.py", "backend/app/twilio_webhooks.py"]
test_files: ["tests/test_resource_bounds.py", "tests/test_state_machine.py"]
verification_method: "test"
---

# NFR-004: Resource bounds (ISO/IEC 25010 resource utilisation; DoS prevention)

## Requirements (implemented)
1. The dashboard event stream SHALL be capped at 2000 entries (`dashboard_api.py:42`).
2. Approval token TTL SHALL be an integer 1-300 s, default 120 (`state_machine.py:54-55`); the SMS code key SHALL expire with the same TTL (`twilio_webhooks.py:70`).
3. Cumulative Rose containment SHALL NOT exceed 600 s (`state_machine.py:112`).

## Requirements (implemented in PLAN-005, ADR-016)
4. The service SHALL use one shared Redis client owned by the FastAPI lifespan (`main.lifespan`, `state_machine.shared_redis`, `connect()`). `CallStateMachine.from_env()` returns a machine with `owns_client=False` that `aclose()` leaves open. The lifespan closes its own client once. Tests: `tests/test_resource_bounds.py::test_lifespan_creates_one_shared_client_and_closes_once`, `test_relay_and_webhooks_do_not_close_shared_client`; `tests/test_state_machine.py::test_client_ownership`.
5. The per-call state key SHALL carry a TTL (`CALL_STATE_TTL_SECONDS`, integer > 600, default 86400, invalid value fails at import) set with `ex=` on every `_update` write, so a live relay poll refreshes it. Tests: `test_state_ttl_set_and_refreshed_on_every_write`, `test_call_state_ttl_env_bounds`, `test_invalid_call_state_ttl_fails_at_import`.
6. `caller_turns` SHALL be capped at `MAX_CALLER_TURNS = 20` (lowest turn id pruned, latest kept) and LLM history at `MAX_HISTORY_MESSAGES = 40` (`Conversation.trim`, user turn first, trims only above the cap). Evidence from pruned turns stays in state, so risk never drops. Tests: `test_resource_bounds.py::test_relay_caps_turns_history_and_prompt`; `test_state_machine.py::test_pruned_window_keeps_earlier_evidence`.
7. A caller prompt SHALL be at most `MAX_PROMPT_CHARS = 1000`, redacted first (on a 2000-char prefix whose final token is dropped when the slice cuts it, `ws_relay.clean_prompt`) and truncated after, so a cut PII fragment is never stored. Tests: `test_resource_bounds.py::test_pre_slice_cut_never_leaks_partial_pii`, `test_resource_bounds.py::test_prompt_truncated_after_redaction`.
8. The `WatchError` retry loop SHALL stop after `MAX_WATCH_RETRIES = 10` jittered attempts (U(0, 10 ms)) and raise `StateContention(RedisError)` with nothing committed. Dashboard maps it to 503 + `Retry-After: 1`, SMS to empty TwiML, `/twilio/status` to 500, the relay to close 1011. Tests: `test_state_machine.py::test_watch_retries_bounded_then_state_contention`, `test_watch_retry_recovers_before_limit`; `test_resource_bounds.py::test_dashboard_contention_returns_503`, `test_sms_contention_is_fail_safe`, `test_status_callback_contention_returns_500`, `test_relay_state_contention_closes_1011`, `test_assessment_contention_falls_back`.

## Known gaps (accepted, PLAN-005)
- If the 2000-char pre-slice falls inside space-separated PII (a phone read as "555 123 4567"), only the last cut token is dropped; a short fragment such as "555 123" sits below redact's 4-8 digit threshold and can be stored. Never the full number; accepted.
- Head-truncation: a caller can pad more than 1000 chars of benign speech in one utterance to push a cue out of that turn. No authority follows from a low score (ADR-001) and later turns are classified again.
- WebSocket frame size relies on uvicorn's default 16 MiB `--ws-max-size`; only prompt length is bounded in code.
- Hangup under contention still sends the Twilio hangup and returns 204; the state is closed later by `/twilio/status` or the TTL.
- The relay `finally` suppresses `RedisError`; the TTL and `/twilio/status` reconcile an unclosed state.
- No TTL sweep: keys written before the deploy get a TTL on their next write; untouched legacy keys never expire.
- `attach(create=True)` after TTL expiry would recreate a fresh state; unreachable in a live call because polling refreshes the TTL.
