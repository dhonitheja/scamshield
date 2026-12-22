import os
import re
from urllib.parse import urlsplit


def public_origin() -> str:
    """Use the configured Twilio-facing origin even behind a TLS terminator."""
    origin = os.environ["PUBLIC_BASE_URL"].rstrip("/")
    parts = urlsplit(origin)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError("PUBLIC_BASE_URL must be a public HTTPS origin")
    return origin


def relay_url() -> str:
    return "wss://" + public_origin().removeprefix("https://") + "/ws/relay"


def validate_startup():
    """Reject unsafe deployment settings without echoing their values."""
    mode = os.getenv("SCAMSHIELD_ENV", "development")
    if mode not in ("development", "production"):
        raise RuntimeError("SCAMSHIELD_ENV must be development or production")
    if os.getenv("SENIOR_MEDIA_BRIDGE") == "1":
        if os.getenv("WHISPER_BRIDGE") != "1" or not re.fullmatch("AP[0-9A-Fa-f]{32}", os.getenv("COACH_APP_SID", "")):
            raise RuntimeError("SENIOR_MEDIA_BRIDGE requires WHISPER_BRIDGE and COACH_APP_SID")
        if not re.fullmatch(r"[1-9][0-9]*", os.getenv("WEB_CONCURRENCY", "1")):
            raise RuntimeError("WEB_CONCURRENCY must be a positive worker count")
    if mode != "production":
        return
    try:
        host = urlsplit(public_origin()).hostname
    except (KeyError, ValueError):
        raise RuntimeError("Configure PUBLIC_BASE_URL") from None
    if host in ("localhost", "127.0.0.1", "::1", "example.ngrok.app"):
        raise RuntimeError("Configure a public PUBLIC_BASE_URL")
    if not re.fullmatch("AC[0-9A-Fa-f]{32}", os.getenv("TWILIO_ACCOUNT_SID", "")):
        raise RuntimeError("Configure TWILIO_ACCOUNT_SID")
    for name in ("TWILIO_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "DASHBOARD_TOKEN"):
        value = os.getenv(name, "").strip()
        if not value or value.lower().startswith("changeme"):
            raise RuntimeError(f"Configure {name}")
    if os.getenv("ANTHROPIC_CLASSIFIER_MODEL", "").strip().lower().startswith("changeme"):
        raise RuntimeError("Configure ANTHROPIC_CLASSIFIER_MODEL")
    if len(os.environ["DASHBOARD_TOKEN"].strip()) < 32:
        raise RuntimeError("Use a random DASHBOARD_TOKEN of at least 32 characters")
    phones = set()
    for name in ("TWILIO_PHONE_NUMBER", "CAREGIVER_PHONE_NUMBER", "SENIOR_PHONE_NUMBER"):
        number = os.getenv(name, "")
        if (
            not re.fullmatch(r"\+[1-9]\d{6,14}", number)
            or re.fullmatch(r"\+1\d{3}55501\d\d", number)
            or number in phones
        ):
            raise RuntimeError(f"Configure a distinct, non-example {name}")
        phones.add(number)
    if os.getenv("COACH_SPIKE") == "1" or os.getenv("SANDBOX_ENABLED") == "1":
        raise RuntimeError("Disable COACH_SPIKE and SANDBOX_ENABLED in production")
