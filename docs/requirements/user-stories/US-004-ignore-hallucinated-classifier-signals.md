---
id: "US-004"
title: "Discard hallucinated or stale scam signals"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-004", "FR-006"]
implements_nfr: ["NFR-001", "NFR-003"]
test_files: ["tests/test_adversarial.py", "tests/test_classifier.py", "tests/test_ws_relay.py"]
epic: "risk-assessment"
---

# US-004: Discard hallucinated or stale scam signals

## Story
As an **operator/deployer**, I want **classifier output to count only when its quote is verifiable and current**, so that **risk scores cannot be inflated or poisoned by model errors**.

## Acceptance Criteria
- [ ] AC-1: Given a signal whose quote is not a normalized (casefolded, whitespace-collapsed) substring of the cited turn, when verify() runs, then the signal is dropped.
- [ ] AC-2: Given a result whose turn_id or POLICY_VERSION does not match the latest turn, when it is verified, then it is rejected (a mismatch raises); a signal with an empty quote is simply dropped.
- [ ] AC-3: Given a classifier result for turn N after turn N+1 began, when apply_classification runs, then the result is rejected as stale and state is unchanged.
- [ ] AC-4: Given a classifier call exceeding 8 s or returning schema-invalid output, when assess runs, then no signals are applied and the assessment fails closed.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_classifier.py::test_classifier_verifies_only_nonempty_quotes_in_cited_turn | Given a signal whose quote is not a normalized (casefolded, whitespace-collapsed) substring of the cited turn, when verify() runs, then the signal is dropped. |
| AC-2 | tests/test_classifier.py::test_wrong_policy_stale_envelope_and_unstructured_routing_rejected | Given a result whose turn_id or POLICY_VERSION does not match the latest turn, when it is verified, then it is rejected (a mismatch raises); a signal with an empty quote is simply dropped. |
| AC-3 | tests/test_adversarial.py::test_late_and_fabricated_evidence_cannot_change_assessment | Given a classifier result for turn N after turn N+1 began, when apply_classification runs, then the result is rejected as stale and state is unchanged. |
| AC-4 | tests/test_ws_relay.py::test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call; tests/test_adversarial.py::test_injected_model_output_through_real_sdk_path (schema-invalid, wrong turn, wrong policy, truncated: FALLBACK) | Given a classifier call exceeding 8 s or returning schema-invalid output, when assess runs, then no signals are applied and the assessment fails closed. Note: the 8 s timeout itself is not exercised; schema-invalid output is covered through the real SDK path. |
