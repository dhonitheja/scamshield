---
id: "ADR-003"
title: "Assessment-gated replies with fixed lines and fail-closed fallback"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001", "NFR-003", "NFR-005"]
evidence: "documented"
---

# ADR-003: Assessment-gated replies with fixed lines and fail-closed fallback

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Replying with free LLM speech before the turn is assessed could coach a scammer or leak information. `ws_relay.py:85-97` (`screened_answer`) and `:107-121` (`assess`, `RESPONSE_SECONDS = 12`).

## Decision
We will verify before speaking: each final prompt starts an assessment task and a `screened_answer` task that awaits `asyncio.shield(assessment)`. No result -> FALLBACK line; Rose -> Rose stream; CONTAINMENT -> fixed CONTAIN line; REVIEW -> fixed CLARIFY line; otherwise the streamed screener reply.

## Consequences
- Positive: high-risk turns never get free model speech; assessment failure is audible as a neutral re-ask, not silence or a leak (NFR-001, NFR-003).
- Negative: replies wait for the classifier (up to 12 s), a latency cost for clean calls (NFR-005 mitigated by streaming only after the gate); fixed lines are repetitive.
