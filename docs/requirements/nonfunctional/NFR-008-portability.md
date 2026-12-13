---
id: "NFR-008"
title: "Portability: runtime and dependency matrix"
type: "nonfunctional"
category: "compatibility"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "partial"
version: "1.3"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["requirements.txt", "dashboard/package.json", "backend/app/twilio_webhooks.py", "backend/app/ws_relay.py", ".github/workflows/ci.yml"]
test_files: ["tests/test_state_machine.py"]
verification_method: "ci-matrix"
---

# NFR-008: Portability and compatibility (ISO/IEC 25010 compatibility)

## Requirements (declared, implemented)
1. The backend SHALL run on Python 3.11+ (uses `asyncio.timeout`, `ws_relay.py:72`).
2. The backend SHALL work with Redis >= 6.2 (GETDEL, `twilio_webhooks.py:116`) and client `redis>=5,<8`; tests use `fakeredis>=2.23,<3`.
3. Backend dependencies SHALL stay within `requirements.txt` ranges (fastapi>=0.115, anthropic>=0.87, twilio>=9, uvicorn>=0.30).
4. The dashboard SHALL build on Next 16.5.1 and React 19.3.1 (`dashboard/package.json`).

5. A CI matrix SHOULD verify items 1-4. Implemented (PLAN-007, ADR-018): `.github/workflows/ci.yml` runs Python 3.11 and 3.13 (ruff, mypy, pytest with coverage) and a dashboard job (Node 22, `npm ci && npm run build`). Redis >= 6.2 is covered through fakeredis (emulates 7.x), not a real service. Python 3.11 is verified: the suite ran on Linux Python 3.11 in Docker with `constraints.txt` (189 passed, PLAN-010); the local venv is 3.13. `implementation_status` stays partial until the CI run is green.
