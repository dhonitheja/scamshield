---
id: "ADR-001"
title: "Deterministic routing with zero LLM authority"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001"]
focus_track: "security"
evidence: "documented"
---

# ADR-001: Deterministic routing with zero LLM authority

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
ScamShield screens calls for a vulnerable resident. An LLM that can place calls, transfer or hang up could be talked into doing so by a scammer (prompt injection). IDEA.md section 4.1 requires that no model output ever confers authority. In code: `personas.py` defines prompts only (no tools); `ws_relay.py:85-97` picks replies from a fixed set by call state; transfers dial only `SENIOR_PHONE_NUMBER` (`twilio_webhooks.py` `transfer_call`); risk bands come from code (ADR-005).

## Decision
We will keep every authority decision (state, risk band, transfer, hangup, alert) in deterministic code. LLMs only (a) classify turns into a strict schema and (b) generate screener speech with no tools. Transfer targets are never taken from caller or model input.

## Consequences
- Positive: a fully compromised prompt cannot transfer, hang up, or reveal a number; behavior is unit-testable (NFR-001).
- Negative: screener speech is not filtered before TTS, so a model could say something unwise (mitigated by ADR-003 fixed lines in Review/Containment). Any new capability must be added in code, never as a model tool.
- FR-015 note: the "contain indefinitely" behavior this ADR's routing implies for CONTAINMENT is superseded by FR-015 (timed disconnect, ADR-012 accepted 2026-12-11, implemented in PLAN-001). The disconnect is itself deterministic code, so this ADR's principle is unchanged.
