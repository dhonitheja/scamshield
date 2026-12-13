---
id: "ADR-015"
title: "Redact once at ingress for classifier input"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-002"]
focus_track: "security"
evidence: "implemented"
---

# ADR-015: Redact once at ingress for classifier input

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

## Context
NFR-002 item 6 (decided at Define) requires that raw digit strings not reach the classifier. Before PLAN-002, `caller_turns[turn_id] = prompt` stored the raw prompt and the classifier received it, while history got `redact(prompt)`. Implemented in PLAN-002: `clean = redact(prompt)` at `ws_relay.py` `relay`. `verify` checks quotes against `caller_turns`.

## Decision
We will redact once at ingress: `caller_turns[turn_id] = redact(prompt)` so classifier, `verify` and `apply_classification` share one string. The classifier prompt will say that `[redacted]` marks masked values. `redact()` is idempotent, so double redaction is safe.

**Decided at Design sign-off (2026-12-11): bump `POLICY_VERSION` from `"scamshield-v1"` to `"scamshield-v2"`.** Accepted cost: in-flight classifier responses carrying v1 fail `verify` during a deploy and fall back to the safe `FALLBACK` reply; gained: an audit signal that the classifier input changed.

## Alternatives considered
- Redact only in the classifier prompt, keep raw in `caller_turns`: two strings drift and quote verification breaks; rejected.
- Leave raw: contradicts NFR-002; rejected.

## Consequences
- Positive: raw numbers never leave the relay process memory; one string for verification.
- Negative: the classifier cannot see digit strings, so amounts and years are masked too ("$5000" -> "$[redacted]"), which may weaken PAYMENT detection; quote checks run against redacted text.
- As built (PLAN-008): the single ingress is `slice, drop cut token, collapse whitespace, redact, cap 1000` in `ws_relay.clean_prompt`. No `POLICY_VERSION` bump: `verify` already whitespace-normalizes, so quotes still match. Known gaps: see ADR-011.
