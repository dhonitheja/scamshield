---
id: "CS-008"
title: "main: application assembly, lifespan, health and logging"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/main.py", "backend/app/logging_setup.py"]
satisfies_fr: ["FR-001", "FR-002", "FR-012"]
satisfies_nfr: ["NFR-004", "NFR-006", "NFR-007", "NFR-008"]
constrained_by_adrs: ["ADR-016", "ADR-017", "ADR-018"]
---

# CS-008: main

## Description
Assembles the FastAPI app. Today it is `lifespan` plus `app = FastAPI(title="ScamShield", lifespan=lifespan)` and three `include_router` calls for `twilio_webhooks`, `ws_relay`, `dashboard_api`. The lifespan (PLAN-005) owns the shared Redis client. `configure()` from `logging_setup` runs at import, and `GET /healthz` and `GET /readyz` are mounted on `app` (PLAN-006).

## Public Interface (current)
`backend.app.main:app`, launched with `uvicorn backend.app.main:app`.

## Invariants
- Routers are included once. `/healthz` and `/readyz` (implemented, PLAN-006) are mounted on `app` directly, outside `/twilio` (signature) and `/api` (bearer), and expose no call data.
- No import-time side effects that need a running event loop (tests call `asyncio.run` repeatedly and import `app`).

## Changes (1 implemented in PLAN-005; 2-3 implemented in PLAN-006; 4 implemented in PLAN-007)
1. **Lifespan (ADR-016, NFR-004.4; implemented, PLAN-005).** As built: `client = state_machine.connect()` inside the running loop, `state_machine.shared_redis = client`, `yield`, then in `finally` the global is reset to `None` (only if it is still this client) and the lifespan closes its own client with `await client.aclose()` (request machines have `owns_client=False`, so only the lifespan closes it). No `ping`, no `socket_timeout`, no `max_connections`. Test: `tests/test_resource_bounds.py::test_lifespan_creates_one_shared_client_and_closes_once`. Original plan text: `@asynccontextmanager async def lifespan(app)`: create `Redis.from_url(REDIS_URL or default)` inside the running loop, publish via a module accessor consumed by `CallStateMachine.from_env()` (CS-004 item 3), `yield`, then `await client.aclose()`. Pass `FastAPI(lifespan=lifespan)`. No `ping` at startup (the app must start with Redis down so `/readyz` can report it). Do not set `socket_timeout` below about 16 s.
2. **Health (ADR-017, NFR-006.1; implemented, PLAN-006).** As built: `READY_TIMEOUT_SECONDS = 1.0`; `readyz` pings `state_machine.shared_redis` under `asyncio.wait_for`; a missing client, a timeout or any error gives 503 `redis_unreachable` with nothing logged. Tests: `tests/test_observability.py`. Original plan: `GET /healthz` returns `{"status":"ok"}` always. `GET /readyz` does `await asyncio.wait_for(client.ping(), 1.0)`; 200 `{"status":"ready"}` or 503 `{"status":"redis_unreachable"}` with no exception text.
3. **Logging (ADR-017, NFR-006.2; implemented, PLAN-006).** As built: `logging_setup.configure()` (idempotent, called at import of `main`) installs one root handler with `JsonFormatter`, sets `backend.app` to INFO, and leaves the root level untouched; `twilio.http_client` stays pinned to WARNING at import of `twilio_webhooks` (PLAN-004), not by `configure()`. `JsonFormatter` parses `event=` key=value messages into JSON fields (values redacted; `call_ref` kept only if 8 hex), redacts and caps free text at 500, logs exceptions as `error_class` only, and sets `ts`/`level`/`logger` last. Ceiling: values containing spaces are truncated. uvicorn logs stay plaintext (run with `--no-access-log`). Original plan: `logging.config` at import of `main` with a small stdlib `JsonFormatter` emitting `ts, level, event, call_ref, error_class`. `call_ref` is the first 8 hex chars of `sha256(sid)`. No caller text, quotes, numbers, tokens or full exception messages. Optional `extra` fields are whitelisted. Helper lives in a new `logging_setup.py` (leaf module).
4. **Tooling (ADR-018, NFR-007; implemented, PLAN-007).** As built: `pyproject.toml` (requires-python >=3.11, pytest `testpaths` and `pythonpath`), Ruff, non-strict mypy on `backend/app`, CI, `.env.example` (adds `CALL_STATE_TTL_SECONDS`, `DISCONNECT_DELAY_SECONDS`). Cross-reference NFR-008 for the Python 3.11 and 3.13 matrix.

## Component Interactions
Imports CS-005, CS-006, CS-007 routers; provides the Redis client to CS-004 (`state_machine.shared_redis`).

## Traceability
| Requirement | Evidence |
|---|---|
| FR-001/002/012 routing | `main.py:6-8` |
| NFR-004.4 (implemented, PLAN-005) | change 1 |
| NFR-006 items 1-2 (implemented, PLAN-006) | changes 2, 3 |
| NFR-007/008 (implemented, PLAN-007) | change 4 |
