---
id: "FR-003"
title: "Assessment-gated reply selection"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py:27-47", "backend/app/ws_relay.py:85-98", "backend/app/ws_relay.py:107-121", "backend/app/personas.py"]
test_files: ["tests/test_ws_relay.py", "tests/test_adversarial.py"]
depends_on: ["FR-004", "FR-005", "FR-006", "FR-011"]
implements: ["US-003", "US-006", "US-010", "US-011", "US-015"]
spec_refs: ["IDEA.md §4 (LLMs never control calls)"]
---

# FR-003: Assessment-gated reply selection

## Description
No reply is spoken until the current caller turn has been assessed and verified. The verified state, not the model, chooses what is said.

## Requirements

### FR-003.1: Await assessment before speaking
`screened_answer` SHALL await the (shielded) assessment of the current turn before sending any reply text.

**Acceptance Criteria:**
- AC-1: No `text` token for turn N is sent before `apply_classification` for turn N completes.
- AC-2: Barge-in does not cancel the assessment of the caller turn.

### FR-003.2: Reply selection order
The reply SHALL be chosen in this order: assessment `None` -> `FALLBACK`; Rose active -> streamed reply with `ROSE_PROMPT`; CONTAINMENT -> fixed `CONTAIN`; REVIEW -> fixed `CLARIFY`; otherwise streamed screener reply.

**Acceptance Criteria:**
- AC-1: In CONTAINMENT the spoken text equals `CONTAIN` and the LLM stream is not called.
- AC-2: In REVIEW the spoken text equals `CLARIFY` and the LLM stream is not called.
- AC-3: A failed/timed-out classification speaks `FALLBACK`.
- AC-4: In SCREENING the screener stream is used with `max_tokens=120`.

### FR-003.3: Assessment fail-closed
Any classifier/verification/state error (or the 12 s wrapper timeout) SHALL yield `None`, leaving the turn unassessed so any issued approval cannot be redeemed.

**Acceptance Criteria:**
- AC-1: After a failed assessment, `approve_transfer` returns False for a previously issued token.

### FR-003.4: Screener has no call authority
The screener prompt SHALL state it cannot transfer, approve or end calls; model output SHALL be treated only as spoken dialogue.

**Acceptance Criteria:**
- AC-1: Injection text in caller speech or model output produces no transfer, hangup, or state change (adversarial test).
- AC-2: `SCREENER_PROMPT` contains the "cannot transfer, approve, or end calls" statement.

### FR-003.5: Post-assessment side effects
On a non-None assessment the server SHALL publish a dashboard event with verified evidence and start a non-blocking caregiver alert task whose failure is logged without text content.

**Acceptance Criteria:**
- AC-1: SMS failure does not fail or delay the spoken reply (untested).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-003.1 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands | ws_relay.py:85-87 |
| FR-003.2 | tests/test_ws_relay.py::test_relay_verifies_only_final_caller_turns_and_enforces_bands (CONTAIN/CLARIFY only); AC-3/AC-4 (FALLBACK on failed assessment; screener stream, max_tokens 120) through the real `stream_reply`: tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path; tests/test_rose_mode.py::test_deadline_ends_call_during_generation | ws_relay.py:88-97 |
| FR-003.3 | tests/test_ws_relay.py::test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call | ws_relay.py:119-121 |
| FR-003.4 | tests/test_adversarial.py::test_untrusted_speech_and_model_output_are_only_dialogue; tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path | personas.py:12-20 |
| FR-003.5 | none for failure isolation (untested); tests/test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay covers publish/alert | ws_relay.py:100-118 |
