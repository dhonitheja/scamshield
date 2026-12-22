import pytest

from backend.app.config import validate_startup


@pytest.fixture
def deployment(monkeypatch):
    for name, value in {
        "SCAMSHIELD_ENV": "production",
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
        "WEB_CONCURRENCY": "1",
    }.items():
        monkeypatch.setenv(name, value)
    validate_startup()
    return monkeypatch


@pytest.mark.parametrize(
    "name,value",
    [
        ("SCAMSHIELD_ENV", "prod"),
        ("PUBLIC_BASE_URL", "http://invalid.example"),
        ("PUBLIC_BASE_URL", "https://example.ngrok.app"),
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
        ("WEB_CONCURRENCY", "2"),
        ("WHISPER_BRIDGE", "0"),
    ],
)
def test_reject_unsafe_configuration(deployment, name, value):
    deployment.setenv(name, value)
    with pytest.raises(RuntimeError) as error:
        validate_startup()
    assert value not in str(error.value).split()
