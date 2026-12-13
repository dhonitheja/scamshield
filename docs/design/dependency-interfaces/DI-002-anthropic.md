---
id: "DI-002"
title: "Anthropic SDK: structured classifier and streaming screener"
type: "dependency-interface"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
package: "anthropic"
version_constraint: ">=0.87,<1"
satisfies_fr: ["FR-003", "FR-004", "FR-005", "FR-011"]
satisfies_nfr: ["NFR-001", "NFR-003", "NFR-005", "NFR-008"]
constrained_by_adrs: ["ADR-001", "ADR-003", "ADR-004", "ADR-015"]
---

# DI-002: Anthropic

## Purpose
Two uses with different authority. The classifier extracts evidence only (ADR-004). The screener produces spoken dialogue only and has no tools (ADR-001). Installed: anthropic 0.125.0; the lower bound 0.87 must provide `messages.parse` with `output_format` and `parsed_output`.

## Classes, Methods and Functions Used
| Item | Where | Use |
|---|---|---|
| `AsyncAnthropic(max_retries=0, timeout=8.0)` as async context manager | `classifier.py:79` | Classifier client; 8 s, no SDK retry |
| `await client.messages.parse(model, max_tokens=1200, system, messages, output_format=Classification)` | `classifier.py:80-86` | Schema-constrained extraction; result `.parsed_output`, `.stop_reason` |
| `AsyncAnthropic(max_retries=0)` | `ws_relay.py:36` | Screener client (outer 12 s `asyncio.timeout`) |
| `async with client.messages.stream(model, max_tokens=120, system, messages)` and `response.text_stream` | `ws_relay.py:37-46` | Token streaming to TTS |

## Data Exchanged
- Classifier request: user message JSON `{"latest_turn_id": int, "caller_turns": {id: text}}` and a system prompt carrying `POLICY_VERSION`. The turns are redacted at ingress (`ws_relay.py` `relay`, ADR-015, PLAN-002) and the prompt states that `[redacted]` masks values; `POLICY_VERSION` is `scamshield-v2`. Response: `Classification` (`turn_id`, `policy_version`, `uncertainty_note`, `signals[{category, turn_id, quote}]`). The model is never given routing power; `verify()` re-checks every field (CS-003).
- Screener request: history from the first user turn (redacted text) and `SCREENER_PROMPT` or `ROSE_PROMPT`. Response: text deltas passed to the socket unfiltered.
- Env: `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, optional `ANTHROPIC_CLASSIFIER_MODEL`.

## Failure behavior
Any exception, timeout, incomplete or `parsed_output is None` result becomes `None` in `assess`, which yields the fixed FALLBACK line and leaves the turn unassessed so approvals fail closed (ADR-003).

## Why This Dependency
`messages.parse` gives a Pydantic-validated response, which is what lets the code treat the model as an untrusted extractor. Replacing it means another provider SDK with equivalent structured output and streaming. CS-003 `classify_turn` and CS-005 `stream_reply` are the only two call sites, and tests already monkeypatch both, so the swap is local. `POLICY_VERSION` should change when the model family changes.
