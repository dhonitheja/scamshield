import hmac
import logging
import os
import re
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException, Request, WebSocket
from starlette.datastructures import FormData
from twilio.request_validator import RequestValidator

from .config import public_origin, relay_url


# Spoken transcripts may contain dashes or spaces between groups of digits.
_SENSITIVE_NUMBER = re.compile(
    r"(?:\+?\d[ .-]*)?\(\d{3}\)[ .-]*\d{3}[ .-]*\d{4}"
    r"|(?<!\d)\d(?:[ .-]?\d){3,}(?!\d)"
)
# Speech-to-text often writes numbers as words ("four one one one") or comma-separated digits.
# Four or more digit tokens in a row are treated as a code; shorter runs stay readable.
# ponytail: no "double five"/"triple" or tens words ("twenty"); add if transcripts show them.
_DIGIT = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d+)"
_SPOKEN_NUMBER = re.compile(rf"\b{_DIGIT}(?:[\s,.-]+{_DIGIT}){{3,}}\b", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[\w-]+")
log = logging.getLogger(__name__)


def redact(text: str) -> str:
    return _SPOKEN_NUMBER.sub("[redacted]", _SENSITIVE_NUMBER.sub("[redacted]", _EMAIL.sub("[redacted]", text)))


def require_dashboard(request: Request) -> None:
    expected = os.getenv("DASHBOARD_TOKEN")
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(value.encode(), expected.encode()):
        raise HTTPException(401, "Caregiver authentication required", headers={"WWW-Authenticate": "Bearer"})


def _valid(url: str, fields: FormData | dict, signature: str) -> bool:
    token = os.getenv("TWILIO_AUTH_TOKEN")
    if not token or not signature:
        return False
    return RequestValidator(token).validate(url, fields, signature)


async def require_twilio_form(request: Request) -> None:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Expected a form-encoded Twilio webhook")
    path = request.scope["raw_path"].decode("ascii")
    query = request.scope["query_string"].decode("ascii")
    url = public_origin() + path + ("?" + query if query else "")
    fields = await request.form()
    if not _valid(url, fields, request.headers.get("x-twilio-signature", "")):
        log.warning("event=signature_rejected channel=form")
        raise HTTPException(403, "Invalid Twilio signature")


def valid_ws_signature(ws: WebSocket) -> bool:
    signature = ws.headers.get("x-twilio-signature", "")
    parts = urlsplit(relay_url())
    query = ws.scope["query_string"].decode("ascii")
    # Twilio deployments can sign the upgrade URL or the WSS URL, with a trailing slash.
    return any(
        _valid(urlunsplit((scheme, parts.netloc, path, query, "")), {}, signature)
        for scheme in ("wss", "https")
        for path in (parts.path, parts.path + "/")
    )
