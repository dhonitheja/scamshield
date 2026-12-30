import asyncio
import os
from backend.vault import capture
from contextlib import asynccontextmanager

from fastapi import FastAPI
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


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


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
