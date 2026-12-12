from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import dashboard_api, state_machine, twilio_webhooks, ws_relay


@asynccontextmanager
async def lifespan(app):
    client = state_machine.connect()  # inside the running loop, never at import
    state_machine.shared_redis = client
    try:
        yield
    finally:
        if state_machine.shared_redis is client:
            state_machine.shared_redis = None
        await client.aclose()


app = FastAPI(title="ScamShield", lifespan=lifespan)
app.include_router(twilio_webhooks.router)
app.include_router(ws_relay.router)
app.include_router(dashboard_api.router)
