from backend.app.main import app as backend
from starlette.responses import Response


async def app(scope, receive, send):
    if scope["type"] == "lifespan" or scope.get("path") in ("/readyz", "/twilio/whisper", "/ws/whisper", "/ws/relay"):
        await backend(scope, receive, send)
    elif scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
    else:
        await Response(status_code=404)(scope, receive, send)
