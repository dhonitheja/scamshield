import pytest

from backend.app.config import validate_startup


@pytest.fixture
def deployment(monkeypatch):
    for name, value in {
        "SCAMSHIELD_ENV": "production",
        "REDIS_URL": "redis://redis:6379/0",
        "REQUIRE_DASHBOARD_MFA": "1",
        "HOUSEHOLD_ID": "fixture",
        "GATEWAY_SIGNING_SECRET": "z" * 40,
        "REQUIRE_TRANSFER_BUDGET": "1",
        "TRANSFER_BUDGET_CENTS": "100",
        "TRANSFER_RESERVE_CENTS": "50",
        "PUBLIC_BASE_URL": "https://voice.example.org",
        "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
        "TWILIO_AUTH_TOKEN": "fixture",
        "ANTHROPIC_API_KEY": "fixture",
        "ANTHROPIC_MODEL": "model",
        "DASHBOARD_TOKEN": "x" * 32,
        "TWILIO_PHONE_NUMBER": "+441632960001",
        "CAREGIVER_PHONE_NUMBER": "+441632960002",
        "SENIOR_PHONE_NUMBER": "+441632960003",
        "WHISPER_BRIDGE": "1",
        "SENIOR_MEDIA_BRIDGE": "1",
        "COACH_APP_SID": "AP" + "b" * 32,
        "WEB_CONCURRENCY": "3",
    }.items():
        monkeypatch.setenv(name, value)
    validate_startup()
    return monkeypatch


@pytest.mark.parametrize(
    "name,value",
    [
        ("SCAMSHIELD_ENV", "prod"),
        ("WHISPER_BRIDGE", "true"),
        ("SENIOR_MEDIA_BRIDGE", "1 "),
        ("SENIOR_TRANSFER_SMS", "yes"),
        ("COACH_SPIKE", "false"),
        ("SANDBOX_ENABLED", "off"),
        ("LOOKUP_ENABLED", "on"),
        ("EVIDENCE_VAULT_ENABLED", "enabled"),
        ("VAULT_CAPTURE_APPROVED", "approved"),
        ("SENIOR_PHONE_NUMBER", "+1" + "\u0661" * 10),
        ("PUBLIC_BASE_URL", "http://invalid.example"),
        ("PUBLIC_BASE_URL", "https://example.ngrok.app"),
        ("PUBLIC_BASE_URL", "https://10.1.2.3"),
        ("PUBLIC_BASE_URL", "https://[::1]"),
        ("PUBLIC_BASE_URL", "https://voice.localhost."),
        ("FORWARDED_ALLOW_IPS", "*"),
        ("FORWARDED_ALLOW_IPS", "127.0.0.1,0.0.0.0/0"),
        ("FORWARDED_ALLOW_IPS", "::/0"),
        ("PUBLIC_BASE_URL", "https://voice.example.org:99999"),
        ("PUBLIC_BASE_URL", "https://voice.example.org:"),
        ("PUBLIC_BASE_URL", "https://voice.example.org//"),
        ("REQUIRE_DASHBOARD_MFA", "0"),
        ("REQUIRE_TRANSFER_BUDGET", "0"),
        ("REQUIRE_MANAGED_STATE", "yes"),
        ("REDIS_URL", ""),
        ("REDIS_URL", "redis://state.example.org/0"),
        ("REDIS_URL", "rediss://state.example.org/0"),
        ("REDIS_URL", "rediss://user:fixture@state.example.org/0?ssl_check_hostname=false"),
        ("GATEWAY_SIGNING_SECRET", "x" * 32),
        ("GATEWAY_SIGNING_SECRET", "changeme" + "z" * 40),
        ("TWILIO_ACCOUNT_SID", "ACxxx"),
        ("TWILIO_AUTH_TOKEN", "changeme"),
        ("ANTHROPIC_MODEL", "changeme-model-id"),
        ("ANTHROPIC_CLASSIFIER_MODEL", "changeme-model-id"),
        ("DASHBOARD_TOKEN", "too-short"),
        ("SENIOR_PHONE_NUMBER", "+12025550103"),
        ("SENIOR_PHONE_NUMBER", "+441632960002"),
        ("COACH_SPIKE", "1"),
        ("SANDBOX_ENABLED", "1"),
        ("COACH_APP_SID", "bad"),
        ("WEB_CONCURRENCY", "0"),
        ("WHISPER_BRIDGE", "0"),
    ],
)
def test_reject_unsafe_configuration(deployment, name, value):
    deployment.setenv(name, value)
    with pytest.raises(RuntimeError) as error:
        validate_startup()
    assert value not in str(error.value).split()


@pytest.mark.parametrize("name", ["REQUIRE_TRANSFER_BUDGET", "REQUIRE_DASHBOARD_MFA"])
def test_production_requires_explicit_policy(deployment, name):
    deployment.delenv(name)
    with pytest.raises(RuntimeError, match=name):
        validate_startup()


def test_managed_state_requires_authenticated_tls(deployment):
    deployment.setenv("REQUIRE_MANAGED_STATE", "1")
    for url in ("redis://redis:6379", "rediss://redis", "rediss://user:fixture@redis/0?ssl_cert_reqs=none"):
        deployment.setenv("REDIS_URL", url)
        with pytest.raises(RuntimeError, match="authenticated TLS"):
            validate_startup()
    deployment.setenv("REDIS_URL", "rediss://user:fixture@redis/0")
    validate_startup()


def test_authenticated_coach_required(deployment):
    deployment.setenv("SENIOR_MEDIA_BRIDGE", "0")
    deployment.delenv("COACH_APP_SID")
    deployment.setenv("COACH_SIP_URI", "sip:coach@voice.example.org")
    deployment.setenv("COACH_SIP_USERNAME", "fixture")
    deployment.delenv("COACH_SIP_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="authenticated coach"):
        validate_startup()
    deployment.setenv("COACH_SIP_PASSWORD", "fixture")
    validate_startup()
