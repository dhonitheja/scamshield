"""Loopback-only, one-shot browser caller for the supervised test. No dialing without --live and a click."""

import asyncio
import sys
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant

from scripts.guardian_live import run, hooks

ORIGIN = "http://127.0.0.1:8876"
SDK = Path(".vault-local/browser/node_modules/@twilio/voice-sdk/dist/twilio.min.js")


def create_app(live):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    identity = uuid.uuid4()
    app.state.key = None
    app.state.task = None
    app.state.started = False

    @app.middleware("http")
    async def local(request: Request, call_next):
        if request.headers.get("host") != "127.0.0.1:8876" or (
            request.method == "POST" and (not live or request.headers.get("origin") != ORIGIN)
        ):
            from fastapi.responses import Response

            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/")
    def home():
        return FileResponse(Path(__file__).with_name("guardian_laptop.html"))

    @app.get("/voice.js")
    def sdk():
        return FileResponse(SDK, media_type="text/javascript")

    @app.post("/register")
    async def register():
        if app.state.started:
            raise HTTPException(409)
        app.state.started = True
        await run(laptop=identity)
        client = hooks.client()
        key = client.new_keys.create(friendly_name="Guardian one-time " + identity.hex)
        app.state.key = key.sid
        token = AccessToken(client.account_sid, key.sid, key.secret, identity="guardian_" + identity.hex, ttl=240)
        token.add_grant(VoiceGrant(incoming_allow=True))
        return {"token": token.to_jwt()}

    @app.post("/start")
    async def start():
        if not app.state.key or app.state.task:
            raise HTTPException(409)
        app.state.task = asyncio.create_task(run(laptop=identity, live=True))
        return {"started": True}

    return app


async def main():
    if not SDK.exists():
        raise SystemExit("Install @twilio/voice-sdk in .vault-local/browser first")
    app = create_app(sys.argv[1:] == ["--live"])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8876, access_log=False))
    serving = asyncio.create_task(server.serve())
    try:
        for _ in range(240):
            if serving.done() or app.state.task:
                break
            await asyncio.sleep(1)
        if app.state.task:
            await app.state.task
    finally:
        server.should_exit = True
        try:
            await serving
        finally:
            if app.state.key:
                if not hooks.client().keys(app.state.key).delete():
                    raise RuntimeError("Check temporary key deletion")
                print("Temporary key deleted")


if __name__ == "__main__":
    asyncio.run(main())
