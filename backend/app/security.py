import hmac
import time
import jwt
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
    r"|(?<!\d)\d(?:[ ./-]?\d){3,}(?!\d)"
)
# Speech-to-text writes numbers as words ("four one one one", "double five", "twenty one"), digits or
# comma/slash/dot-separated groups. Runs worth four or more digits are masked; shorter runs stay readable.
_ONES = r"zero|oh|one|two|three|four|five|six|seven|eight|nine"
_TENS = r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
_TEENS = r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
_TOKEN = rf"(?:(?:double|triple)\s+(?:{_ONES}|\d)|{_TEENS}|{_TENS}|{_ONES}|\d+)"
_SEP = r"[\s,./-]+"
_LOCAL_DIGIT = (
    r"cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|"
    r"शून्य|जीरो|ज़ीरो|एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ|"
    r"సున్నా|జీరో|ఒకటి|రెండు|మూడు|నాలుగు|ఐదు|ఆరు|ఏడు|ఎనిమిది|తొమ్మిది"
)
_DIGIT_WORD = rf"(?:{_LOCAL_DIGIT}|{_ONES}|\d+)"
_MULTILINGUAL_CODE = re.compile(rf"(?<!\w){_DIGIT_WORD}(?:{_SEP}{_DIGIT_WORD})+(?!\w)", re.I)
_SPOKEN_RUN = re.compile(rf"\b{_TOKEN}(?:{_SEP}{_TOKEN})*\b", re.IGNORECASE)
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+")
_CURRENCY_BEFORE = re.compile(r"[$€£]\s*$")
_CURRENCY_AFTER = re.compile(r"\s*(?:dollars?|bucks|euros?|pounds?|usd)\b", re.IGNORECASE)


def _is_amount(match: re.Match[str]) -> bool:
    """A comma-grouped number counts as money only with a currency marker beside it; otherwise it may be a code."""
    text = match.string
    return bool(_CURRENCY_BEFORE.search(text[: match.start()]) or _CURRENCY_AFTER.match(text, match.end()))


_ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060\ufeff]")
_EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[\w-]+")
log = logging.getLogger(__name__)


def _digits_in(run: str) -> int:
    """Digits a spoken run stands for. A unit word right after a tens word ("twenty one") adds none."""
    total, after_tens = 0, False
    for tok in re.findall(_TOKEN, run, re.IGNORECASE):
        word = tok.lower()
        if word.isdigit():
            total += len(word)
        elif word.startswith(("double", "triple")):
            total += 2 if word.startswith("double") else 3
        elif re.fullmatch(_TENS, word):
            total += 2
            after_tens = True
            continue
        elif re.fullmatch(_TEENS, word):
            total += 2
        elif not after_tens:
            total += 1
        after_tens = False
    return total


def _mask_spoken(match: re.Match[str]) -> str:
    run = match.group()
    if _THOUSANDS.fullmatch(run) and _is_amount(match):  # "$4,500,000" stays readable; "code 123,456" does not
        return run
    return "[redacted]" if _digits_in(run) >= 4 else run


def _mask_local(match: re.Match[str]) -> str:
    run = match.group()
    if re.search(rf"(?<!\w)(?:{_LOCAL_DIGIT})(?!\w)", run, re.I):
        if sum(len(word) if word.isdigit() else 1 for word in re.split(_SEP, run)) >= 4:
            return "[redacted]"
    return run


def redact(text: str) -> str:
    text = _ZERO_WIDTH.sub("", text)
    if re.search(_LOCAL_DIGIT, text, re.I):
        text = _MULTILINGUAL_CODE.sub(_mask_local, text)
    return _SPOKEN_RUN.sub(_mask_spoken, _SENSITIVE_NUMBER.sub("[redacted]", _EMAIL.sub("[redacted]", text)))


async def require_dashboard(request: Request) -> None:
    from . import cognito

    if cognito.enabled():
        await cognito.authorize(request)
        return
    expected = os.getenv("DASHBOARD_TOKEN")
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(value.encode(), expected.encode()):
        raise HTTPException(401, "Caregiver authentication required", headers={"WWW-Authenticate": "Bearer"})
    if os.getenv("REQUIRE_DASHBOARD_MFA") == "1":
        try:
            claims = jwt.decode(
                request.headers.get("x-scamshield-identity", ""),
                os.environ["GATEWAY_SIGNING_SECRET"],
                algorithms=["HS256"],
                audience=os.environ["HOUSEHOLD_ID"],
                issuer="scamshield-gateway",
                options={"require": ["exp", "iat", "sub", "amr", "role", "aud", "iss"], "strict_aud": True},
            )
            if (
                not isinstance(claims["sub"], str)
                or not claims["sub"].strip()
                or not isinstance(claims["amr"], list)
                or not all(isinstance(method, str) and method.strip() for method in claims["amr"])
                or "mfa" not in claims["amr"]
                or claims["role"] != "caregiver"
                or type(claims["exp"]) is not int
                or type(claims["iat"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= 300
                or claims["exp"] <= time.time()
            ):
                raise ValueError
            request.state.identity_until = claims["exp"]
        except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError):
            raise HTTPException(401, "Verified caregiver session required") from None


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


def valid_ws_signature(ws: WebSocket, url: str | None = None) -> bool:
    signature = ws.headers.get("x-twilio-signature", "")
    parts = urlsplit(url or relay_url())
    query = ws.scope["query_string"].decode("ascii")
    # Twilio deployments can sign the upgrade URL or the WSS URL, with a trailing slash.
    return any(
        _valid(urlunsplit((scheme, parts.netloc, path, query, "")), {}, signature)
        for scheme in ("wss", "https")
        for path in (parts.path, parts.path + "/")
    )
