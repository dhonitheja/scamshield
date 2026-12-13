# Define-phase review checklist

| # | Check | Attempt 1 | Attempt 2 | Attempt 3 |
|---|---|---|---|---|
| 1 | Inventory: FR/NFR/US files, README, matrix, checklist present | FAIL: index files missing | PASS | PASS |
| 2 | Front matter has required fields; NFRs have focus_track | PASS | PASS | PASS |
| 3 | Source anchors resolve to real lines | FAIL: classifier.py, twilio_webhooks.py out of range | PASS | PASS |
| 4 | Every cited test exists and pins the claimed behavior | FAIL: US tables cited wrong files | FAIL: 8 cells cite tests that don't assert the claim | PASS |
| 5 | FR↔US links bidirectional; every FR has a story | FAIL: FR `implements` held spec text | PASS | PASS |
| 6 | Every user-configurable option has acceptance criteria | FAIL: REDIS_URL, BACKEND_ORIGIN, TWILIO_ACCOUNT_SID | FAIL: FR-010.5 misstated behavior | PASS |
| 7 | Requirement language (SHALL/SHOULD; As a… I want… so that…) | FAIL: NFRs not in SHALL form | FAIL: FR-005.4, NFR-002/006 items, US-008 AC-4 | PASS |

All attempts on 2026-12-11. Gate VERDICT: PASS on attempt 3. Suite: 61 passed.

## Rework applied after attempt 1

- FR: `implements` now lists US IDs and spec text moved to `spec_refs`. Anchors fixed. FR-004.4 re-mapped. ACs added for REDIS_URL (FR-006.7), BACKEND_ORIGIN (FR-013.5) and TWILIO_ACCOUNT_SID (FR-010.5). Untested ACs marked.
- NFR: criteria rewritten as SHALL statements, using "target TBD (open decision)" where no number exists. The transcript-at-rest claim is corrected. The coverage notes reflect `tests/test_adversarial.py`.
- US: every test cell is `file::test_name` or `none`. Inaccurate ACs are reworded (US-004, US-006, US-017).
- All types: `status: accepted` plus `implementation_status`.
- Orchestrator: README, traceability matrix (generated, link check clean) and this checklist. Counts recorded as 14/8/19. Suite: 61 passed.

## Open decisions for human sign-off

1. Low-band message capture: add a planned FR?
2. High-risk auto-disconnect: add a planned FR, or keep containment as is?
3. LLM-driven clarify mode: add it, or keep the fixed sentence?
4. Classifier input redaction (NFR-002): redact before classifying, or document the exception?
