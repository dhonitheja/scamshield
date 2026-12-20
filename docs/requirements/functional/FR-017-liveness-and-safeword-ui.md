---
id: "FR-017"
title: "Liveness phrase and dashboard safe-word setup"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-19"
author: "claude"
source_files: ["backend/app/ws_relay.py", "dashboard/app/page.js"]
test_files: ["tests/test_liveness.py", "dashboard/tests/caregiver-actions.test.jsx"]
depends_on: ["FR-005", "FR-016"]
spec_refs: ["IDEA.md §8", "docs/design/adrs/ADR-023-liveness-phrase.md"]
---

# FR-017: Liveness phrase and safe-word setup

### FR-017.1: Liveness phrase
On the first reply in the Review band, the relay SHALL ask the caller to repeat 3 words chosen with `secrets` from a fixed list with no number words. It SHALL be asked at most once per call (re-asked only if the caller talked over it before hearing it). The Review band is state REVIEW, or AWAITING_APPROVAL with current risk 40 or more (the Review SMS issues an approval token, which moves the call to AWAITING_APPROVAL). In the Review band, replies after the phrase SHALL be the fixed `CLARIFY` line, never the open screener. A call in AWAITING_APPROVAL below risk 40 (dashboard approval of a low-risk caller) keeps screener replies.

### FR-017.2: Scoring
On the next final caller turn, code SHALL check that the phrase words appear in order within 20 s of the ask. A wrong or late answer SHALL add `KIN_WEIGHTS["challenge_failed"]` (+25) under adjustment `liveness`, before that turn's reply is chosen. A pass SHALL add nothing. The model never scores it.

### FR-017.3: Safe-word setup
The dashboard SHALL let the caregiver set the keypad safe word (6-12 digits) via `PUT /api/safeword` with the bearer token. The digits SHALL be read once from the form, cleared, never held in component state, never shown, and a rejection SHALL show only the rule.

**Acceptance Criteria:**
- `tests/test_liveness.py`: fresh words never redacted; in-order match with filler passes; wrong order, missing word, empty and late answers fail; wrong answer gives risk 65 and `{"liveness": 25}`; correct answer adds nothing and is not re-asked; talking over the phrase re-asks without penalty.
- `caregiver-actions.test.jsx`: safe word sent once with the bearer token, field cleared, digits absent from the page; 422 shows the rule.
