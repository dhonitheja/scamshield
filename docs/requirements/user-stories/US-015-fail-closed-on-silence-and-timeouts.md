---
id: "US-015"
title: "Calls degrade safely on silence and timeouts"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "senior living alone"
implements_fr: ["FR-002", "FR-003"]
implements_nfr: ["NFR-003"]
test_files: ["tests/test_ws_relay.py"]
epic: "resilience"
---

# US-015: Calls degrade safely on silence and timeouts

## Story
As a **senior living alone**, I want **the agent to handle silence, slow models and errors safely**, so that **a failure never leaves me exposed or the line hanging**.

## Acceptance Criteria
- [ ] AC-1: Given 15 s of caller silence, when the first timeout fires, then one REPROMPT is spoken.
- [ ] AC-2: Given silence persists after the reprompt, when the next timeout fires, then {"type":"end"} is sent.
- [ ] AC-3: Given the reply LLM exceeds 12 s or errors, when the reply runs, then the call falls back to a fixed line rather than hanging.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_ws_relay.py::test_idle_caller_gets_one_reprompt_then_session_ends | Given 15 s of caller silence, when the first timeout fires, then one REPROMPT is spoken. |
| AC-2 | tests/test_ws_relay.py::test_idle_caller_gets_one_reprompt_then_session_ends | Given silence persists after the reprompt, when the next timeout fires, then {"type":"end"} is sent. |
| AC-3 | tests/test_ws_relay.py::test_provider_timeout_finishes_turn_and_accepts_next_prompt | Given the reply LLM exceeds 12 s or errors, when the reply runs, then the call falls back to a fixed line rather than hanging. |
