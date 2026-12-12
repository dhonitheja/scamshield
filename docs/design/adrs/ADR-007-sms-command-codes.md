---
id: "ADR-007"
title: "SMS command codes and claim-before-send alerts"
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

# ADR-007: SMS command codes and claim-before-send alerts

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
The caregiver acts by SMS. Carriers treat STOP/END/CANCEL (and similar) as opt-out keywords, which would silently disable alerts. `twilio_webhooks.py:55-128` (`notify_risk`, `sms`).

## Decision
We will define exactly two inbound commands, `HANGUP <code>` and `APPROVE <code> <token>`, bound to the call by a code stored `SET NX EX` (digest key), never STOP/END/CANCEL. Inbound SMS requires the Twilio signature and From/To checks. Alerts are rate-limited per band by claiming (`claim_alert`) before sending, so concurrent tasks cannot double-send.

## Consequences
- Positive: no carrier-keyword collisions; one alert per band under concurrency (FR-008).
- Negative: the claim is consumed before delivery, so a send failure would lose the alert for that band; ADR-014 (implemented, PLAN-004) adds `release_alert` to compensate. Commands are strict, so a typo is a no-op.
