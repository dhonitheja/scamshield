---
id: "NFR-008"
title: "Portability: runtime and dependency matrix"
type: "nonfunctional"
category: "compatibility"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "partial"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["requirements.txt", "dashboard/package.json", "backend/app/twilio_webhooks.py", "backend/app/ws_relay.py"]
test_files: ["tests/test_state_machine.py"]
verification_method: "ci-matrix"
---

# NFR-008: Portability and compatibility (ISO/IEC 25010 compatibility)

## Requirements (declared, implemented)
1. The backend SHALL run on Python 3.11+ (uses `asyncio.timeout`, `ws_relay.py:72`).
2. The backend SHALL work with Redis >= 6.2 (GETDEL, `twilio_webhooks.py:116`) and client `redis>=5,<8`; tests use `fakeredis>=2.23,<3`.
3. Backend dependencies SHALL stay within `requirements.txt` ranges (fastapi>=0.115, anthropic>=0.87, twilio>=9, uvicorn>=0.30).
4. The dashboard SHALL build on Next 16.5.1 and React 19.3.1 (`dashboard/package.json`).

## Requirement (planned)
5. A CI matrix SHOULD verify items 1-4. None exists; versions and matrix breadth: target TBD (open decision, depends on NFR-007).
