import os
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
