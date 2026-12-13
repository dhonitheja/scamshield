---
id: "ADR-002"
title: "Redis WATCH/MULTI optimistic transactions with hash-tagged JSON snapshot"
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

# ADR-002: Redis WATCH/MULTI optimistic transactions with hash-tagged JSON snapshot

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Call state is mutated concurrently by the relay (turns, polls), SMS/dashboard handlers and alert tasks, possibly across workers. State must never be lost or double-spent (single-use credentials). `state_machine.py `_update`` (`_update`).

## Decision
We will store each call as one JSON `CallSnapshot` at `scamshield:{sha256(sid)}:state` with the approval digest at `...:approval` (same hash tag, same slot), and mutate it only through `_update`: WATCH both keys, MGET, run a pure transition, MULTI, SET, EXEC, retry on `WatchError`.

## Consequences
- Positive: atomic compare-and-set without Lua or locks; transitions are pure functions and easy to test (FR-006); the SID hash avoids punctuation and enumeration in keys.
- Negative: the retry loop was unbounded (bounded at 10 by ADR-016, PLAN-005) and every `snapshot()` call is also a write transaction, so the 0.25 s poll adds ~4 writes/s/call of WATCH contention; no TTL on the state key (added by ADR-016, PLAN-005); `CallSnapshot(**json)` crashes on unknown fields in a rolling deploy and needs defaults for new fields. ADR-016 (implemented, PLAN-005) addresses bounds and TTL; ADR-014 (implemented, PLAN-004, no snapshot field) and ADR-016 both touch `_update` (ADR-012 chose Option B and added only the `close_message(unless_rose)` guard, shipped in PLAN-001).
