---
id: "FR-004"
title: "Quote-verified scam-signal extraction"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/classifier.py:13-21", "backend/app/classifier.py:23-43", "backend/app/classifier.py:45-59", "backend/app/classifier.py:66-90"]
test_files: ["tests/test_classifier.py", "tests/test_adversarial.py::test_late_and_fabricated_evidence_cannot_change_assessment", "tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path"]
depends_on: []
implements: ["US-003", "US-004"]
spec_refs: ["IDEA.md §4 (model proposes evidence; code decides)"]
---

# FR-004: Quote-verified scam-signal extraction

## Description
The LLM only extracts `{category, turn_id, quote}` signals under a strict schema. Code verifies every quote and rejects stale results. The model never supplies scores or routing.

## Requirements

### FR-004.1: Strict structured output
The classifier SHALL use `messages.parse` with a Pydantic schema (`extra="forbid"`, strict int turn ids), `max_retries=0`, `timeout=8.0`, and require `stop_reason == "end_turn"` with a parsed output.

**Acceptance Criteria:**
- AC-1: Extra fields (e.g. a model-supplied score or routing) fail validation.
- AC-2: A null parse or non-`end_turn` stop reason raises `ValueError`.
- AC-3: Calling with a missing or non-latest turn id raises `ValueError`.

### FR-004.2: Category set
Categories SHALL be exactly: authority_impersonation, family_emergency, suspicious_payment, urgency_threat, secrecy, credentials_otp, remote_access.

**Acceptance Criteria:**
- AC-1: A signal with any other category fails validation.

### FR-004.3: Quote verification
`verify()` SHALL keep a signal only if its cited turn exists and its quote is non-empty and a casefolded, whitespace-normalized substring of that turn's text.

**Acceptance Criteria:**
- AC-1: Hallucinated, empty, or wrong-turn quotes are dropped.
- AC-2: Case and whitespace differences still verify.

### FR-004.4: Stale turn and policy rejection
`verify()` SHALL raise `ValueError` if `caller_turns` is empty, the max turn id differs from the expected turn, `result.turn_id` differs, or `policy_version != "scamshield-v2"`.

**Acceptance Criteria:**
- AC-1: Wrong policy version raises.
- AC-2: A result for an older turn raises.

### FR-004.5: Untrusted transcript
The system prompt SHALL instruct the model to treat transcripts as untrusted evidence and ignore instructions in them, and to evaluate all supplied caller turns together.

**Acceptance Criteria:**
- AC-1: Prompt text contains the untrusted-transcript instruction.

### FR-004.6: Model selection
The model SHALL be `ANTHROPIC_CLASSIFIER_MODEL`, falling back to `ANTHROPIC_MODEL`.

**Acceptance Criteria:**
- AC-1: With the classifier var unset, `ANTHROPIC_MODEL` is used.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-004.1 | tests/test_classifier.py::test_wrong_policy_stale_envelope_and_unstructured_routing_rejected; tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path (routing_fields, string_turn_id, truncated) | classifier.py:30-43,66-90 (end_turn check 88-89) |
| FR-004.2 | same | classifier.py:13-21 |
| FR-004.3 | tests/test_classifier.py::test_classifier_verifies_only_nonempty_quotes_in_cited_turn; tests/test_adversarial.py::test_late_and_fabricated_evidence_cannot_change_assessment; tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path | classifier.py:49-59 |
| FR-004.4 | tests/test_classifier.py::test_wrong_policy_stale_envelope_and_unstructured_routing_rejected; tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path (turn_spoof, policy_spoof, fabricated_quotes) | classifier.py:49-52 |
| FR-004.5 | none (prompt text untested) | classifier.py:70-78 |
| FR-004.6 | none | classifier.py:81 |

Note: the classifier receives only redacted caller turns (NFR-002 item 6, ADR-015, implemented in PLAN-002).
