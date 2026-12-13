---
id: "DI-005"
title: "FastAPI, Starlette, Pydantic, uvicorn, python-multipart, httpx (server stack)"
type: "dependency-interface"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
package: "fastapi, uvicorn[standard], python-multipart, httpx"
version_constraint: "fastapi>=0.115,<1; uvicorn[standard]>=0.30,<1; python-multipart>=0.0.20,<1; httpx>=0.27,<1"
satisfies_fr: ["FR-001", "FR-002", "FR-012", "FR-014"]
satisfies_nfr: ["NFR-001", "NFR-004", "NFR-008"]
constrained_by_adrs: ["ADR-009", "ADR-010", "ADR-016", "ADR-017"]
---

# DI-005: Server stack

## Purpose
HTTP, WebSocket and SSE serving. Installed: fastapi 0.167.0, starlette 1.10.0, pydantic 2.14.4 (transitive, also used directly by `classifier.py` and `dashboard_api.py`).

## Interfaces Used
- `FastAPI`, `APIRouter(prefix, dependencies=[Depends(...)])`, `Depends`, `HTTPException`, `Request`, `Response`, `Header` (`main.py`, `twilio_webhooks.py`, `dashboard_api.py`, `security.py`).
- `WebSocket`, `@router.websocket`, `receive_json`, `send_json`, `close(code)`, `WebSocketDisconnect` (`ws_relay.py`). Note the default max frame size (16 MiB) is a trust-boundary concern (NFR-004.7).
- `StreamingResponse` for SSE (`dashboard_api.py:59-65`). `request.form()` and `starlette.datastructures.FormData` for Twilio forms (`security.py:41-49`); `request.scope["raw_path"]` is used to sign the exact path.
- Planned: `FastAPI(lifespan=...)` and `/healthz`, `/readyz` (CS-008).
- **uvicorn[standard]**: ASGI server, `uvicorn backend.app.main:app` (provides the `websockets` implementation needed for `/ws/relay`). Planned: run behind a TLS terminator; `PUBLIC_BASE_URL` rather than forwarded headers is authoritative (ADR-010).
- **python-multipart**: required by Starlette to parse form bodies. No direct import.
- **httpx**: no import in `backend/app`. It is a dependency of the Anthropic SDK and of `fastapi.testclient.TestClient`. Declared in `requirements.txt` explicitly; it may move to dev requirements or be dropped from the manifest once `requirements-dev.txt` exists (ADR-018), with a check that the Anthropic SDK pins its own.

## Data Exchanged
Form-urlencoded (Twilio), JSON (dashboard, relay frames), `text/event-stream`.

## Why This Dependency
Native async routes, WebSocket support, dependency injection (router-level auth) and Pydantic validation in one small stack. To replace: another ASGI framework with WebSockets and streaming responses (Starlette directly is the smallest step); the router-level auth dependencies in CS-002 would become middleware.
