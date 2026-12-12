---
id: "ADR-005"
title: "Fixed category weights, sticky peak and 0-39/40-69/70+ bands"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001"]
evidence: "documented"
---

# ADR-005: Fixed category weights, sticky peak and 0-39/40-69/70+ bands

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Risk must be explainable and not model-chosen. `classifier.py:23-27` (WEIGHTS), `:62-63` (`risk_score`, cap 100), `state_machine.py` `CallSnapshot.risk_state` (peak >= 70 -> CONTAINMENT; current >= 40 -> REVIEW).

## Decision
We will score by fixed per-category weights, de-duplicated per category, capped at 100; track `peak_risk` monotonically; band as 0-39 Screening, 40-69 Review, 70+ Containment, where containment is driven by the peak (sticky).

## Consequences
- Positive: deterministic, auditable, testable scoring; a scammer cannot "talk risk back down" out of containment.
- Negative: weights are hand-tuned constants; no per-call false-positive recovery from Containment except caregiver action; changing weights changes behavior for all calls.
