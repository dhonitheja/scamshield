---
id: "CS-008"
title: "main: application assembly, lifespan, health and logging"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/main.py"]
satisfies_fr: ["FR-001", "FR-002", "FR-012"]
satisfies_nfr: ["NFR-004", "NFR-006", "NFR-007", "NFR-008"]
constrained_by_adrs: ["ADR-016", "ADR-017", "ADR-018"]
---

# CS-008: main

## Description
Assembles the FastAPI app. Today it is 8 lines: `app = FastAPI(title="ScamShield")` (`main.py:5`) and three `include_router` calls (`:6-8`) for `twilio_webhooks`, `ws_relay`, `dashboard_api`. There is no lifespan, no logging setup and no health route.

## Public Interface (current)
`backend.app.main:app`, launched with `uvicorn backend.app.main:app`.

## Invariants
- Routers are included once. `/healthz` and `/readyz` (planned) are mounted on `app` directly, outside `/twilio` (signature) and `/api` (bearer), and expose no call data.
- No import-time side effects that need a running event loop (tests call `asyncio.run` repeatedly and import `app`).

## Planned changes
1. **Lifespan (ADR-016, NFR-004.4).** `@asynccontextmanager async def lifespan(app)`: create `Redis.from_url(REDIS_URL or default)` inside the running loop, publish via a module accessor consumed by `CallStateMachine.from_env()` (CS-004 item 3), `yield`, then `await client.aclose()`. Pass `FastAPI(lifespan=lifespan)`. No `ping` at startup (the app must start with Redis down so `/readyz` can report it). Do not set `socket_timeout` below about 16 s.
2. **Health (ADR-017, NFR-006.1).** `GET /healthz` returns `{"status":"ok"}` always. `GET /readyz` does `await asyncio.wait_for(client.ping(), 1.0)`; 200 `{"status":"ready"}` or 503 `{"status":"redis_unreachable"}` with no exception text.
3. **Logging (ADR-017).** `logging.config` at import of `main` with a small stdlib `JsonFormatter` emitting `ts, level, event, call_ref, error_class`. `call_ref` is the first 8 hex chars of `sha256(sid)`. No caller text, quotes, numbers, tokens or full exception messages. Optional `extra` fields are whitelisted. Helper lives in a new `logging_setup.py` (leaf module).
4. **Tooling (ADR-018, NFR-007).** `pyproject.toml` (requires-python >=3.11, pytest `testpaths` and `pythonpath`), Ruff, non-strict mypy on `backend/app`, CI, `.env.example` (adds `CALL_STATE_TTL_SECONDS`, `DISCONNECT_DELAY_SECONDS`). Cross-reference NFR-008 for the Python 3.11 and 3.13 matrix.

## Component Interactions
Imports CS-005, CS-006, CS-007 routers; provides the Redis client to CS-004.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-001/002/012 routing | `main.py:6-8` |
| NFR-004.4 (planned) | change 1 |
| NFR-006 (planned) | changes 2, 3 |
| NFR-007/008 (planned) | change 4 |
