---
id: "FR-005"
title: "Deterministic risk scoring and bands"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/classifier.py:23-27", "backend/app/classifier.py:62-63", "backend/app/state_machine.py:26-50", "backend/app/state_machine.py:153-185"]
test_files: ["tests/test_classifier.py::test_verified_categories_dedup_cap_and_reevaluation", "tests/test_state_machine.py::test_risk_bands", "tests/test_state_machine.py::test_high_risk_survives_reconnect_and_later_low_risk"]
depends_on: ["FR-004", "FR-006"]
implements: ["US-005"]
spec_refs: ["IDEA.md §4 (peak >= 70 containment is permanent)"]
---

# FR-005: Deterministic risk scoring and bands

## Description
Risk is computed in code from verified categories only. Current risk can fall; peak risk never does.

## Requirements

### FR-005.1: Category weights
Weights SHALL be: authority 25, family 25, payment 30, urgency 15, secrecy 20, credentials 25, remote 20.

**Acceptance Criteria:**
- AC-1: `risk_score({cat: n})` equals the weight for each single category.

### FR-005.2: Dedupe and cap
Score SHALL be `min(100, sum of weights over distinct categories)`; repeated signals of one category SHALL count once.

**Acceptance Criteria:**
- AC-1: Two payment signals score 30.
- AC-2: All seven categories (sum 160) score 100.

### FR-005.3: Current vs peak
Each applied assessment SHALL set `current_risk` and `peak_risk = max(peak, current)`. Evidence verified in turns outside the current window SHALL be retained.

**Acceptance Criteria:**
- AC-1: A later low-risk assessment lowers `current_risk` but not `peak_risk`.
- AC-2: After reconnect, earlier verified categories persist.

### FR-005.4: Bands
The band SHALL be CONTAINMENT when `peak_risk >= 70` (sticky), otherwise REVIEW when `current_risk >= 40`, otherwise SCREENING.

**Acceptance Criteria:**
- AC-1: Scores 39/40/69/70 map to SCREENING/REVIEW/REVIEW/CONTAINMENT.
- AC-2: After peak >= 70 the state stays CONTAINMENT regardless of later score or reconnect.

### FR-005.5: Score input validation
`apply_risk` SHALL reject any non-int or out-of-[0,100] score.

**Acceptance Criteria:**
- AC-1: `apply_risk(..., 101)` and `True`/float raise `ValueError`.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-005.1 | tests/test_classifier.py::test_verified_categories_dedup_cap_and_reevaluation | classifier.py:23-27 |
| FR-005.2 | same | classifier.py:62-63 |
| FR-005.3 | tests/test_state_machine.py::test_high_risk_survives_reconnect_and_later_low_risk; tests/test_classifier.py::test_reconnect_keeps_earlier_categories_and_rejects_late_result | state_machine.py:153-185 |
| FR-005.4 | tests/test_state_machine.py::test_risk_bands | state_machine.py:44-49 |
| FR-005.5 | none direct | state_machine.py:146-151 |
