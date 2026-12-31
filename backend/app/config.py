import os
import re
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

from . import languages, transfer_guard


def public_origin() -> str:
    """Use the configured Twilio-facing origin even behind a TLS terminator."""
    origin = os.environ["PUBLIC_BASE_URL"].removesuffix("/")
    parts = urlsplit(origin)
    if (
        parts.scheme != "https"
        or not origin.startswith("https://")
        or any(c.isspace() or ord(c) < 32 for c in origin)
        or parts.port == 0
        or parts.netloc.endswith(":")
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
    from . import cognito

    cognito.validate()
    probe = os.getenv("OPERATIONS_PROBE_TOKEN", "")
    if probe and (
        not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", probe)
        or probe.lower().startswith("changeme")
        or any(
            probe == os.getenv(name)
            for name in (
                "TWILIO_AUTH_TOKEN",
                "DASHBOARD_TOKEN",
                "GATEWAY_SIGNING_SECRET",
                "COGNITO_SESSION_KEY",
                "ANTHROPIC_API_KEY",
            )
        )
    ):
        raise RuntimeError("Configure a separate operations probe secret")
    mode = os.getenv("SCAMSHIELD_ENV", "development")
    if mode == "production":
        for name in (
            "WHISPER_BRIDGE",
            "SENIOR_MEDIA_BRIDGE",
            "SENIOR_TRANSFER_SMS",
            "COACH_SPIKE",
            "SANDBOX_ENABLED",
            "LOOKUP_ENABLED",
            "EVIDENCE_VAULT_ENABLED",
            "VAULT_CAPTURE_APPROVED",
        ):
            if os.getenv(name, "0") not in ("0", "1"):
                raise RuntimeError(f"{name} must be 0 or 1")
        for name in ("REQUIRE_DASHBOARD_MFA", "REQUIRE_TRANSFER_BUDGET"):
            if os.getenv(name) != "1":
                raise RuntimeError(f"Production requires {name}")
    if os.getenv("REQUIRE_MANAGED_STATE", "0") not in ("0", "1"):
        raise RuntimeError("Invalid managed state policy")
    transfer_guard.limit()
    transfer_guard.controls()
    endpoint = os.getenv("REDIS_URL", "")
    bundled = endpoint == "redis://redis:6379/0"
    if os.getenv("REQUIRE_MANAGED_STATE") == "1" or (mode == "production" and not bundled):
        try:
            state = urlsplit(endpoint)
            if (
                state.scheme != "rediss"
                or not state.hostname
                or not state.password
                or state.query
                or state.fragment
                or state.port == 0
                or state.netloc.endswith(":")
                or any(c.isspace() or ord(c) < 32 for c in endpoint)
                or not re.fullmatch(r"(?:/[0-9]*)?", state.path)
            ):
                raise ValueError
        except ValueError:
            raise RuntimeError("Configure a private authenticated TLS Redis endpoint") from None
    if os.getenv("REQUIRE_DASHBOARD_MFA", "0") not in ("0", "1") or os.getenv("REQUIRE_TRANSFER_BUDGET", "0") not in (
        "0",
        "1",
    ):
        raise RuntimeError("Invalid production policy")
    if os.getenv("REQUIRE_DASHBOARD_MFA") == "1":
        secret = os.getenv("COGNITO_SESSION_KEY" if cognito.enabled() else "GATEWAY_SIGNING_SECRET", "")
        if (
            len(secret.strip()) < 32
            or secret != secret.strip()
            or secret.lower().startswith("changeme")
            or secret in (os.getenv("DASHBOARD_TOKEN"), os.getenv("TWILIO_AUTH_TOKEN"), os.getenv("ANTHROPIC_API_KEY"))
            or not re.fullmatch("[a-zA-Z0-9_-]{3,64}", os.getenv("HOUSEHOLD_ID", ""))
        ):
            raise RuntimeError("Configure an independent gateway secret and household identifier")
    if os.getenv("AI_GUARD", "0") not in ("0", "1"):
        raise RuntimeError("AI_GUARD must be 0 or 1")
    backup = os.getenv("ANTHROPIC_BACKUP_CLASSIFIER_MODEL", "").strip()
    if backup and (
        backup.lower().startswith("changeme")
        or backup == (os.getenv("ANTHROPIC_CLASSIFIER_MODEL") or os.getenv("ANTHROPIC_MODEL"))
    ):
        raise RuntimeError("Configure a distinct backup classifier or leave it empty")
    if os.getenv("TRANSFER_GUARD", "0") not in ("0", "1"):
        raise RuntimeError("TRANSFER_GUARD must be 0 or 1")
    languages.selected("VOICE_LANGUAGE")
    languages.selected("SENIOR_LANGUAGE")
    if os.getenv("VOICE_AUTO_DETECT", "0") not in ("0", "1"):
        raise RuntimeError("VOICE_AUTO_DETECT must be 0 or 1")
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
    if not host or not _public_host(host.rstrip(".")):
        raise RuntimeError("Configure a public PUBLIC_BASE_URL")
    for peer in os.getenv("FORWARDED_ALLOW_IPS", "").split(","):
        if peer.strip():
            try:
                if ip_network(peer.strip()).prefixlen == 0:
                    raise ValueError
            except ValueError:
                raise RuntimeError("Specify trusted proxy addresses in FORWARDED_ALLOW_IPS") from None
    if os.getenv("WHISPER_BRIDGE") == "1":
        app = os.getenv("COACH_APP_SID")
        if app:
            if not re.fullmatch("AP[0-9A-Fa-f]{32}", app):
                raise RuntimeError("Configure COACH_APP_SID")
        elif not (
            re.fullmatch(r"sip:[A-Za-z0-9._-]+@[A-Za-z0-9.-]+", os.getenv("COACH_SIP_URI", ""))
            and all(os.getenv(k, "").strip() for k in ("COACH_SIP_USERNAME", "COACH_SIP_PASSWORD"))
        ):
            raise RuntimeError("Configure an authenticated coach destination")
    if not re.fullmatch("AC[0-9A-Fa-f]{32}", os.getenv("TWILIO_ACCOUNT_SID", "")):
        raise RuntimeError("Configure TWILIO_ACCOUNT_SID")
    for name in ("TWILIO_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "DASHBOARD_TOKEN"):
        if name == "DASHBOARD_TOKEN" and cognito.enabled():
            continue
        value = os.getenv(name, "").strip()
        if not value or value.lower().startswith("changeme"):
            raise RuntimeError(f"Configure {name}")
    if os.getenv("ANTHROPIC_CLASSIFIER_MODEL", "").strip().lower().startswith("changeme"):
        raise RuntimeError("Configure ANTHROPIC_CLASSIFIER_MODEL")
    if not cognito.enabled() and len(os.environ["DASHBOARD_TOKEN"].strip()) < 32:
        raise RuntimeError("Use a random DASHBOARD_TOKEN of at least 32 characters")
    phones = set()
    for name in ("TWILIO_PHONE_NUMBER", "CAREGIVER_PHONE_NUMBER", "SENIOR_PHONE_NUMBER"):
        number = os.getenv(name, "")
        if (
            not re.fullmatch(r"\+[1-9][0-9]{6,14}", number)
            or re.fullmatch(r"\+1\d{3}55501\d\d", number)
            or number in phones
        ):
            raise RuntimeError(f"Configure a distinct, non-example {name}")
        phones.add(number)
    if os.getenv("COACH_SPIKE") == "1" or os.getenv("SANDBOX_ENABLED") == "1":
        raise RuntimeError("Disable COACH_SPIKE and SANDBOX_ENABLED in production")


def _public_host(host: str) -> bool:
    try:
        address = ip_address(host)
    except ValueError:
        return (
            "." in host
            and host != "example.ngrok.app"
            and not host.endswith((".localhost", ".local", ".internal"))
            and host.split(".")[-1].isalpha()
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split("."))
        )
    return address.is_global and not address.is_multicast
