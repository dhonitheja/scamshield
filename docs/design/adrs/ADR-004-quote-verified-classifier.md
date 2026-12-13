---
id: "ADR-004"
title: "Quote-verified, strict-schema classifier output"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001", "NFR-003"]
evidence: "documented"
---

# ADR-004: Quote-verified, strict-schema classifier output

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
The classifier is an LLM and can hallucinate signals. `classifier.py:10` (`POLICY_VERSION`), `:49-60` (`verify`), `:66-90` (`classify_turn`, `AsyncAnthropic(max_retries=0, timeout=8.0)`).

## Decision
We will accept classifier output only if it validates against a strict Pydantic schema, echoes the latest turn ID and `POLICY_VERSION`, and every signal's quote appears (normalized) in the caller's text. Failures drop the signals. The SDK does not retry and times out at 8 s.

## Consequences
- Positive: hallucinated evidence cannot raise risk (US-004); stale or mismatched responses are rejected.
- Negative: a paraphrased but real signal is lost; no retry means a transient API error loses that turn's evidence (fail-closed to FALLBACK, ADR-003). Changing the prompt or categories should change `POLICY_VERSION` (see ADR-015 open question).
