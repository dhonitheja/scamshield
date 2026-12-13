---
id: "US-005"
title: "Risk scoring drives deterministic bands"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-005", "FR-006"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_classifier.py", "tests/test_state_machine.py"]
epic: "risk-assessment"
---

# US-005: Risk scoring drives deterministic bands

## Story
As a **family caregiver**, I want **risk to be computed by fixed code weights and mapped to Screening, Review or Containment**, so that **I can trust alerts reflect evidence in the call and not model opinion**.

## Acceptance Criteria
- [ ] AC-1: Given verified signals in categories authority 25, family 25, payment 30, urgency 15, secrecy 20, credentials 25, remote 20, when the score is computed, then distinct categories are summed once each and capped at 100.
- [ ] AC-2: Given current risk >= 40 and peak < 70, when the band is evaluated, then the band is REVIEW.
- [ ] AC-3: Given peak risk reaches >= 70 at any time, when later turns lower current risk, then the band stays CONTAINMENT (sticky).
- [ ] AC-4: Given concurrent classifier writers, when state transitions run, then WATCH/MULTI updates keep state atomic with no lost updates.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_classifier.py::test_verified_categories_dedup_cap_and_reevaluation | Given verified signals in categories authority 25, family 25, payment 30, urgency 15, secrecy 20, credentials 25, remote 20, when the score is computed, then distinct categories are summed once each and capped at 100. |
| AC-2 | tests/test_state_machine.py::test_risk_bands | Given current risk >= 40 and peak < 70, when the band is evaluated, then the band is REVIEW. |
| AC-3 | tests/test_state_machine.py::test_high_risk_survives_reconnect_and_later_low_risk | Given peak risk reaches >= 70 at any time, when later turns lower current risk, then the band stays CONTAINMENT (sticky). |
| AC-4 | tests/test_state_machine.py::test_replacement_binding_authentication_and_atomic_single_use | Given concurrent classifier writers, when state transitions run, then WATCH/MULTI updates keep state atomic with no lost updates. Note: partial: the test races approve_transfer, not classifier writes. |
