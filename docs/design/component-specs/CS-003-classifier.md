---
id: "CS-003"
title: "classifier: quote-verified signal extraction and risk scoring"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/classifier.py"]
satisfies_fr: ["FR-004", "FR-005", "FR-003"]
satisfies_nfr: ["NFR-001", "NFR-002", "NFR-003"]
constrained_by_adrs: ["ADR-001", "ADR-004", "ADR-005", "ADR-015"]
---

# CS-003: classifier

## Description
The LLM only extracts `{category, turn_id, quote}` signals. Verification, weights and the score are code (ADR-001, ADR-004, ADR-005). Leaf module (imports `anthropic` and `pydantic` only).

## Public Interface
- `POLICY_VERSION = "scamshield-v2"` (`classifier.py:10`; bumped from v1 in PLAN-002, ADR-015).
- `class Category(StrEnum)` (`:13`): seven categories. `WEIGHTS: dict[Category,int]` (`:23`): 25/25/30/15/20/25/20.
- `class Signal(BaseModel)` (`:30`) with `category: Category, turn_id: StrictInt, quote: str`, `extra="forbid"`.
- `class Classification(BaseModel)` (`:37`): `turn_id: StrictInt, policy_version: str, uncertainty_note: str, signals: list[Signal]`, `extra="forbid"`.
- `normalized(text) -> str` (`:45`): casefold plus whitespace collapse.
- `verify(result, turn_id, caller_turns) -> Classification` (`:49`): raises `ValueError` when `caller_turns` is empty, `max(caller_turns) != turn_id`, `result.turn_id != turn_id` or the policy mismatches. Drops each signal whose normalized quote is empty or not a substring of the cited turn.
- `risk_score(evidence: dict[str,int]) -> int` (`:62`): sum of weights over distinct categories, capped at 100.
- `async classify_turn(turn_id, caller_turns) -> Classification` (`:66`): `AsyncAnthropic(max_retries=0, timeout=8.0)`, `messages.parse(..., output_format=Classification, max_tokens=1200)` (`:79-80`). Model is `ANTHROPIC_CLASSIFIER_MODEL` or `ANTHROPIC_MODEL`. Raises `ValueError` if `parsed_output is None` or `stop_reason != "end_turn"`.

## Invariants
- Weights and bands never come from model output. `risk_score` input is a category-to-turn map, so duplicates collapse.
- The latest caller turn must be the maximum key of `caller_turns` (callers must not prune it; see CS-005 planned bounds).
- Verified quotes are exact (normalized) substrings of the supplied turn text.
- Failure of the call is an exception, never a default "safe" result.

## Internal Data Structures
Pydantic models above; `WEIGHTS` table.

## Key Algorithms
Substring grounding of quotes; additive capped scoring. The prompt (`:70-78`) tells the model to treat transcripts as untrusted.

## Component Interactions
- Called by CS-005 `assess` (`ws_relay.py:107`). `verify` and `risk_score` are also called by CS-004 `apply_classification` (`state_machine.py:153-168`).

## Planned changes
- ADR-015 (NFR-002.6, decided at Define): the classifier keeps receiving the `caller_turns` dict it is given; CS-005 stores redacted text at `ws_relay.py `relay` (`clean_prompt`)`, so no signature change. Implemented in PLAN-002: the system prompt (`classifier.py:77`) states that `[redacted]` marks masked values, and `POLICY_VERSION` was bumped to `scamshield-v2` (ADR-015, accepted). The bump invalidates in-flight v1 results on a rolling deploy, because `verify` rejects mismatches; they fall back to FALLBACK.
- NFR-003.4 unchanged: 8 s, no retries.
- NFR-006: failures stay as exceptions; CS-005 `assess` logs `event=assessment_failed` with `call_ref` and `error_class` only (implemented, PLAN-006).

## Traceability
| Requirement | Evidence |
|---|---|
| FR-004 | `classifier.py:30-60`, `:66-90` |
| FR-005 | `classifier.py:23`, `:62-63` |
| FR-003 (input to gated reply) | `classifier.py:49-59` |
| NFR-003.4 | `classifier.py:79` |
| NFR-002.6 (implemented, PLAN-002) | via `ws_relay.py `relay` (`clean_prompt`)` |
