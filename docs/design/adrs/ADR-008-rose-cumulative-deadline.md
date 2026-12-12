---
id: "ADR-008"
title: "Rose containment as a persisted cumulative 600 s budget"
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

# ADR-008: Rose containment as a persisted cumulative 600 s budget

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Grandma Rose is a time-boxed stalling persona the caregiver enables from the dashboard, only in CONTAINMENT. Without a cap, a call could be held indefinitely. `state_machine.py:97-120` (`set_rose`, `deadline = min(now + duration, rose_started_at + 600)`), enforced by the relay control poll in `ws_relay.py`.

## Decision
We will persist `rose_started_at`/`rose_deadline` in the snapshot, default duration `ROSE_DURATION_SECONDS` (120 s), with a cumulative cap of 600 s per call from first start. The relay's 0.25 s poll ends the call at the deadline.

## Consequences
- Positive: bounded stalling that survives reconnects; the deadline is part of the wake calculation, so idle calls are still cut off.
- Negative: only the relay that holds the socket can end the call; if the relay is gone the deadline is not enforced by Twilio.
- FR-015 note: containment without Rose used to continue indefinitely and "disabling Rose returned to ordinary containment". FR-015 (ADR-012, implemented in PLAN-001) supersedes that: a contained call without Rose ends after DISCONNECT_DELAY_SECONDS, and disabling Rose re-arms that delay; the Rose budget then also governs when the disconnect timer is suppressed (re-armed on Rose off).
