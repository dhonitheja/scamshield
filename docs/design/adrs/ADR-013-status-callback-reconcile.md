---
id: "ADR-013"
title: "Twilio status callback reconciles call state (FR-014)"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-003"]
evidence: "implemented"
---

# ADR-013: Twilio status callback reconciles call state (FR-014)

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

## Implementation
Implemented in PLAN-003: `events.py` holds `STREAM` and `publish_call` (re-exported by `dashboard_api`); `close_message(sid, external=True)` returns None if already closed and clears `relay_id`; `status()` publishes only when it returns a snapshot.

## Context
A caller can hang up while no relay is attached to flip state, leaving the dashboard showing a live call. FR-014 adds a Twilio status callback. `twilio_webhooks.py` currently exposes `status()` (line ~27). `twilio_webhooks` cannot import `dashboard_api` (it would create a cycle: `dashboard_api` imports `twilio_webhooks`), but FR-014 must publish to the dashboard stream.

## Decision
We will, on terminal statuses (completed, busy, failed, no-answer, canceled), call `close_message(sid)` with no `relay_id` through `_update`. An unknown SID raises `KeyError` -> respond 204 and create no state. Non-terminal statuses are ignored. Handling is idempotent. We will move `publish_call` and `STREAM` into a neutral module (for example `events.py`) and keep re-exports in `dashboard_api`, because tests reference `dashboard_api.STREAM` and `dashboard_api.stream_events`. We will publish only if the state actually changed, to avoid duplicate dashboard events.

## Alternatives considered
- Import `dashboard_api` lazily inside the handler: avoids the move but hides a cycle and is fragile; rejected.
- Have the relay alone reconcile: fails when no relay is attached; rejected.
- Create state for unknown SIDs: lets forged but signed noise create keys; rejected.

## Consequences
- Positive: dashboard and state reflect real call end; no new state for unknown SIDs.
- Negative: a module move touches imports and test references; the closed-state check is the in-transaction `close_message(external=True)` flag (returns `None` when already closed), so no separate before/after snapshot is needed; status callback ordering is not guaranteed by Twilio (idempotency covers it).
