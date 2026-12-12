---
id: "NFR-004"
title: "Resource bounds: Redis lifecycle, state TTL, bounded history and input"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "partial"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/state_machine.py", "backend/app/ws_relay.py", "backend/app/main.py", "backend/app/dashboard_api.py"]
test_files: ["tests/test_state_machine.py"]
verification_method: "test"
---

# NFR-004: Resource bounds (ISO/IEC 25010 resource utilisation; DoS prevention)

## Requirements (implemented)
1. The dashboard event stream SHALL be capped at 2000 entries (`dashboard_api.py:42`).
2. Approval token TTL SHALL be an integer 1-300 s, default 120 (`state_machine.py:54-55`); the SMS code key SHALL expire with the same TTL (`twilio_webhooks.py:70`).
3. Cumulative Rose containment SHALL NOT exceed 600 s (`state_machine.py:112`).

## Requirements (planned, all values open decisions)
4. The service SHALL use one shared Redis client with application lifespan management. Currently absent.
5. The per-call state key SHALL expire after abandonment: TTL target TBD (open decision). Currently none.
6. `caller_turns` and LLM `history` SHALL be bounded per call (`ws_relay.py:142,51`): maximum turns target TBD (open decision).
7. Caller prompt length SHALL be bounded: maximum characters target TBD (open decision).
8. The WatchError retry loop SHALL have a retry limit (`state_machine.py:70,87`): limit target TBD (open decision).
