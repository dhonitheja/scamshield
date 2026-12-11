from fastapi import FastAPI

from . import dashboard_api, twilio_webhooks, ws_relay

app = FastAPI(title="ScamShield")
app.include_router(twilio_webhooks.router)
app.include_router(ws_relay.router)
app.include_router(dashboard_api.router)
