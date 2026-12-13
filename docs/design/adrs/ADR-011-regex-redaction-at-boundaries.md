---
id: "ADR-011"
title: "Regex redaction of digit strings and emails at output boundaries"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-002"]
focus_track: "security"
evidence: "documented"
---

# ADR-011: Regex redaction of digit strings and emails at output boundaries

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Callers speak card numbers, SSNs, phone numbers and emails. They must not reach SMS, the dashboard stream or LLM history. `security.py:13-22` (`_SENSITIVE_NUMBER`, `_EMAIL`, `redact`).

## Decision
We will redact with regexes (4+ digits allowing spaces/dots/dashes, parenthesized phone numbers, emails -> `[redacted]`) at every output boundary: dashboard transcript events, SMS evidence, and LLM conversation history. `redact` is idempotent.

## Consequences
- Positive: simple, dependency-free, testable; no raw transcripts at rest.
- Negative: heuristic (spelled-out digits and unusual formats can pass); the raw prompt was formerly held in `caller_turns` and sent to the classifier; ADR-015 (implemented in PLAN-002) now redacts once at ingress (`ws_relay.py` `relay`), so only redacted text reaches `caller_turns` and the classifier.
- As built (PLAN-008): callers collapse whitespace before `redact` (`clean_prompt`, `notify_risk`), so digit groups split by double spaces, tabs or newlines are masked; the regex is unchanged. Known gaps (follow-up): comma/slash-separated groups, spoken-word numbers and zero-width separators still pass.
