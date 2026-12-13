---
id: "DESIGN-TRACE"
title: "Design traceability matrix"
type: "traceability"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
---

# Design Traceability

Source: CS/DI frontmatter (`satisfies_fr`, `satisfies_nfr`, `constrained_by_adrs`) and the ADRs. ADR-012..018 are `accepted` (user sign-off 2026-12-11).

## 1. FR -> CS (every FR covered)

| FR | CS | DI | Governing ADR | Source |
|----|----|----|---------------|--------|
| FR-001 voice webhook | CS-001, CS-002, CS-006, CS-008 | DI-001, DI-005 | ADR-010 | config.py, security.py, twilio_webhooks.py |
| FR-002 relay session | CS-001, CS-002, CS-005, CS-008 | DI-001, DI-005 | ADR-003, ADR-010 | ws_relay.py, security.py |
| FR-003 verified reply | CS-003, CS-005 | DI-002 | ADR-003 | ws_relay.py:85-121 |
| FR-004 classifier | CS-003 | DI-002 | ADR-004 | classifier.py:10, 49-90 |
| FR-005 risk scoring | CS-003, CS-004 | DI-002 | ADR-005 | classifier.py:23-27, 62-63; state_machine.py |
| FR-006 call state | CS-004, CS-005 | DI-003 | ADR-002 | state_machine.py `_update` |
| FR-007 transfer approval | CS-004, CS-006 | DI-001, DI-003 | ADR-006 | state_machine.py:187-218 |
| FR-008 SMS alerts | CS-004, CS-005, CS-006 | DI-001, DI-003 | ADR-007, ADR-014 | twilio_webhooks.py `notify_risk`, `sms` |
| FR-009 SMS commands | CS-006 | DI-001, DI-003 | ADR-007, ADR-014 | twilio_webhooks.py `sms` |
| FR-010 transfer/hangup | CS-006, CS-007 | DI-001 | ADR-001, ADR-006, ADR-014 | twilio_webhooks.py `transfer_call`, `hangup_call` |
| FR-011 Rose | CS-004, CS-005, CS-007, CS-009 | DI-002 | ADR-008 | state_machine.py:97-120 |
| FR-012 dashboard API | CS-002, CS-007, CS-008, CS-009 | DI-003, DI-004, DI-005 | ADR-009 | dashboard_api.py |
| FR-013 dashboard UI | CS-009 | DI-004 | ADR-009 | dashboard/app/page.js (tests in dashboard/tests, PLAN-010) |
| FR-014 status callback | CS-002, CS-004, CS-006, CS-007 | DI-001, DI-005 | ADR-013 | twilio_webhooks.py `status()`, state_machine.py `close_message`, events.py (implemented, PLAN-003) |
| FR-015 high-risk disconnect | CS-004, CS-005, CS-006, CS-009 | DI-001 | ADR-012, ADR-014 | ws_relay.py, state_machine.py (implemented, PLAN-001); dashboard notice in page.js (PLAN-009); AC-1 "update_call exactly once" holds on the success path (ADR-014 allows a 2nd attempt on failure) |

## 2. NFR -> CS/DI and ADR (every NFR covered)

| NFR | CS | DI | ADR |
|-----|----|----|-----|
| NFR-001 security | CS-001..004, CS-006, CS-007, CS-009 | DI-001..005 | ADR-001, 002, 003, 004, 005, 006, 007, 008, 009, 010, 012 |
| NFR-002 privacy | CS-002, CS-003, CS-005, CS-006, CS-007, CS-009 | DI-003 | ADR-006, 011, 015, 017 |
| NFR-003 resilience | CS-003, CS-004, CS-005, CS-006 | DI-001, DI-002 | ADR-002, 003, 004, 007, 008, 012, 013, 014 |
| NFR-004 resource bounds (implemented, PLAN-005) | CS-004, CS-005, CS-006, CS-007, CS-008 | DI-003, DI-005 | ADR-009, 016 |
| NFR-005 latency | CS-005 | DI-002 | ADR-003 |
| NFR-006 observability (items 1-2 implemented, PLAN-006) | CS-002, CS-005, CS-006, CS-008 | - | ADR-017 |
| NFR-007 maintainability (items 5-6 implemented, PLAN-007, PLAN-008) | CS-008 | - | ADR-018 |
| NFR-008 portability (item 5 implemented, PLAN-007) | CS-008, CS-009 | DI-001..005 | ADR-009, ADR-018 |

## 3. DI -> FR

| DI | FR |
|----|----|
| DI-001 Twilio | FR-001, 002, 007, 008, 009, 010, 014, 015 |
| DI-002 Anthropic | FR-003, 004, 005, 011 |
| DI-003 Redis | FR-006, 007, 008, 009, 012 |
| DI-004 Next.js rewrite | FR-012, 013 |
| DI-005 FastAPI stack | FR-001, 002, 012, 014 |

## 4. ADR -> NFR (and FR)

| ADR | Status | NFR | FR |
|-----|--------|-----|----|
| ADR-001 | accepted | NFR-001 | FR-010 |
| ADR-002 | accepted | NFR-001, 003 | FR-006 |
| ADR-003 | accepted | NFR-001, 003, 005 | FR-002, 003 |
| ADR-004 | accepted | NFR-001, 003 | FR-004 |
| ADR-005 | accepted | NFR-001 | FR-005 |
| ADR-006 | accepted | NFR-001, 002 | FR-007, 010 |
| ADR-007 | accepted | NFR-001, 003 | FR-008, 009 |
| ADR-008 | accepted | NFR-001, 003 | FR-011 |
| ADR-009 | accepted | NFR-001, 004, 008 | FR-012, 013 |
| ADR-010 | accepted | NFR-001 | FR-001, 002 |
| ADR-011 | accepted | NFR-002 | FR-008, 012 |
| ADR-012 | accepted | NFR-001, 003 | FR-015 |
| ADR-013 | accepted | NFR-003 | FR-014 |
| ADR-014 | accepted (implemented, PLAN-004) | NFR-003 | FR-008, 009, 010, 015 |
| ADR-015 | accepted | NFR-002 | FR-004 |
| ADR-016 | accepted (implemented, PLAN-005) | NFR-004 | FR-006, FR-009, FR-010, FR-012, FR-014 |
| ADR-017 | accepted | NFR-006, 002 | - |
| ADR-018 | accepted | NFR-007, 008 | - |

## 5. Component -> constraining ADRs (from `constrained_by_adrs`)

| Component | ADRs |
|-----------|------|
| CS-001 config | 010 |
| CS-002 security | 010, 011, 015, 017 |
| CS-003 classifier | 001, 004, 005, 015 |
| CS-004 state_machine | 001, 002, 005, 006, 008, 012, 013, 014, 016 |
| CS-005 ws_relay | 001, 003, 008, 011, 012, 014, 015, 016, 017 |
| CS-006 twilio_webhooks | 001, 006, 007, 010, 013, 014, 017 |
| CS-007 dashboard_api | 006, 008, 009, 011, 013, 014, 016 |
| CS-008 main | 016, 017, 018 |
| CS-009 dashboard-client | 006, 009, 011, 012 |
| DI-001 twilio | 001, 007, 010, 014 |
| DI-002 anthropic | 001, 003, 004, 015 |
| DI-003 redis | 002, 006, 007, 009, 016 |
| DI-004 nextjs-rewrite | 006, 009, 018 |
| DI-005 fastapi-stack | 009, 010, 016, 017 |

## 6. Verification

- All FR-001..FR-015 appear in section 1 with at least one CS and ADR. All NFR-001..NFR-008 appear in section 2.
- Gaps and notes:
  - ADR-001 and ADR-008 behavior "contain indefinitely" is superseded by FR-015 (ADR-012 accepted, implemented in PLAN-001).
  - ADR-011 and ADR-015 interact: ADR-015 (implemented in PLAN-002, NFR-002.6) redacts once at ingress (`ws_relay.py` `relay`), so the classifier receives only redacted text.
  - ADR-012(A) and ADR-016 change `_update`/`CallSnapshot` (new fields need defaults). ADR-014 added NO CallSnapshot fields (release_alert reuses the *_alert_claimed flags; implemented in PLAN-004, ahead of ADR-012(A)/ADR-016). ADR-016 (PLAN-005) added no CallSnapshot field (`ex=` on the SET, bounded loop).
  - NFR-006 item 3 (metrics) is deferred in ADR-017 (no metrics sink chosen).
  - ADR-013 moved `publish_call`/`STREAM` to `events.py` with re-exports (done, PLAN-003).
  - ADR-012..018 are accepted (2026-12-11); ADR-012, ADR-013, ADR-014, ADR-015, ADR-016 and ADR-017 are implemented so far (PLAN-001, PLAN-003, PLAN-004, PLAN-002, PLAN-005, PLAN-006); ADR-018 is implemented (PLAN-007).
  - Former bug (ws_relay finally: close_message before gather(alerts)) is fixed in PLAN-001 (alerts awaited, bounded by ALERT_WAIT_SECONDS=5).
- ADR status: 18 accepted, 0 proposed, 0 superseded or deprecated.
