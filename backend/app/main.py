import asyncio
import hmac
import os
from backend.vault import capture
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import (
    coach_spike,
    cognito,
    config,
    dashboard_api,
    logging_setup,
    rate_limit,
    sandbox,
    state_machine,
    transfer_guard,
    twilio_webhooks,
    whisper_bridge,
    ws_relay,
)

READY_TIMEOUT_SECONDS = 1.0  # ADR-017 fixes the readiness PING bound at 1 s

logging_setup.configure()


@asynccontextmanager
async def lifespan(app):
    config.validate_startup()
    client = state_machine.connect()  # inside the running loop, never at import
    state_machine.shared_redis = client
    try:
        async with capture.lifespan():
            yield
    finally:
        if state_machine.shared_redis is client:
            state_machine.shared_redis = None
        await client.aclose()


app = FastAPI(
    title="ScamShield",
    lifespan=lifespan,
    openapi_url=None if os.getenv("SCAMSHIELD_ENV") == "production" else "/openapi.json",
)
app.include_router(twilio_webhooks.router)
app.include_router(ws_relay.router)
app.include_router(coach_spike.router)
app.include_router(whisper_bridge.router)  # off unless WHISPER_BRIDGE=1 (ADR-027)
app.include_router(whisper_bridge.ws_router)
app.include_router(dashboard_api.router)
app.include_router(cognito.router)
app.include_router(sandbox.router)  # off unless SANDBOX_ENABLED=1
app.add_middleware(rate_limit.RateLimit)  # every /twilio, /api and /ws request; health probes stay unlimited


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError):
    # Framework validation details can include the submitted credential or safe word.
    return JSONResponse({"detail": "Invalid request"}, status_code=422, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.get("/internal/operations", include_in_schema=False)
async def operations_probe(request: Request):
    headers = {"Cache-Control": "no-store"}
    token = os.getenv("OPERATIONS_PROBE_TOKEN", "")
    if len(token.strip()) < 32 or not hmac.compare_digest(
        request.headers.get("authorization", "").encode(), ("Bearer " + token).encode()
    ):
        return JSONResponse({}, status_code=404, headers=headers)
    try:
        async with asyncio.timeout(2):
            status = await transfer_guard.overview(state_machine.shared_redis)
        return JSONResponse(
            {
                "paused": status["control"] == "paused",
                "drained": status["active"] == 0,
                "capacity": status["active"] >= status["capacity"],
                "budget": bool(status["budget"] and status["reserved"] + status["reserve"] > status["budget"]),
                "coach_loss": status["coach_loss"],
                "ai_restricted": status["ai_restricted"],
            },
            headers=headers,
        )
    except Exception:
        return JSONResponse({}, status_code=503, headers=headers)


@app.get("/readyz")
async def readyz():
    try:
        client = state_machine.shared_redis
        if client is None:
            raise RuntimeError
        async with asyncio.timeout(READY_TIMEOUT_SECONDS):
            if os.getenv("REQUIRE_MANAGED_STATE") == "1":
                await transfer_guard.check_primary(client)
            else:
                await client.ping()  # type: ignore[misc]
    except Exception:
        return JSONResponse({"status": "redis_unreachable"}, status_code=503)
    return {"status": "ready"}
