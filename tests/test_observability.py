"""NFR-006 items 1-2 / US-019 AC-3 / NFR-002 (ADR-017, PLAN-006): JSON-lines logs without PII, unauthenticated
/healthz and /readyz (shared Redis PING, 1 s bound, fixed bodies)."""

import asyncio
import hashlib
import json
import logging
import re
import sys
import time
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import logging_setup, main, state_machine, ws_relay
from backend.app.logging_setup import JsonFormatter, call_ref
from backend.app.main import app
from backend.app.state_machine import CallStateMachine
from test_adversarial import SID, signed

PHONE = "+15551234567"
STATUS_URL = "https://demo.test/twilio/status"
TWILIO_ERROR = "event=twilio_error op=%s attempt=%d/%d error_class=%s http_status=%s"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-secret")
    # Teardown restores the global so a lifespan or test override never leaks into other files.
    monkeypatch.setattr(state_machine, "shared_redis", None, raising=False)


@pytest.fixture
def restore_logging():
    root, app_log = logging.getLogger(), logging.getLogger("backend.app")
    handlers, root_level, app_level = list(root.handlers), root.level, app_log.level
    yield
    root.handlers[:] = handlers
    root.setLevel(root_level)
    app_log.setLevel(app_level)


def lifespan_with(monkeypatch, fake):
    monkeypatch.setattr(state_machine, "connect", lambda: fake)
    return TestClient(app)


def record(msg, args=(), level=logging.ERROR, exc_info=None):
    return logging.LogRecord("backend.app.test", level, __file__, 1, msg, args, exc_info)


# US-019 AC-3; NFR-006.1: liveness answers without auth, signature or Redis (lifespan not entered).
def test_healthz_ok_without_auth_or_redis(env):
    resp = TestClient(app).get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# US-019 AC-3; NFR-006.1: readiness PINGs the lifespan's shared client; no auth headers needed.
def test_readyz_ready_with_shared_client(env, monkeypatch):
    with lifespan_with(monkeypatch, FakeRedis()) as client:
        resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}


# NFR-006.1 failure; security (unauthenticated route leaks internals): PING error -> 503 with the fixed body
# only, never the exception text or Redis URL/credentials.
def test_readyz_503_when_ping_fails_without_detail(env, monkeypatch):
    fake = FakeRedis()
    fake.ping = AsyncMock(side_effect=ConnectionError("redis://:s3cret@db:6379"))
    with lifespan_with(monkeypatch, fake) as client:
        resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "redis_unreachable"}
    assert "s3cret" not in resp.text and "redis://" not in resp.text


# NFR-006.1 boundary; security (probe as DoS lever): a hanging PING is cut at READY_TIMEOUT_SECONDS.
def test_readyz_bounded_when_ping_hangs(env, monkeypatch):
    fake = FakeRedis()

    async def hang():
        await asyncio.sleep(10)

    fake.ping = hang
    monkeypatch.setattr(main, "READY_TIMEOUT_SECONDS", 0.05)
    with lifespan_with(monkeypatch, fake) as client:
        started = time.monotonic()
        resp = client.get("/readyz")
        elapsed = time.monotonic() - started
    assert resp.status_code == 503
    assert resp.json() == {"status": "redis_unreachable"}
    assert elapsed < 2


# NFR-006.1 edge (ADR-016): no shared client (lifespan not running) -> 503, no new client is built.
def test_readyz_503_without_shared_client(env, monkeypatch):
    def no_connect():
        raise AssertionError("readyz must not build a client")

    monkeypatch.setattr(state_machine, "connect", no_connect)
    resp = TestClient(app).get("/readyz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "redis_unreachable"}


# NFR-006.2 (ADR-014 format unchanged): existing event lines become JSON fields, plus reserved ts/level/logger.
def test_json_formatter_keeps_existing_event_fields():
    out = json.loads(JsonFormatter().format(
        record(TWILIO_ERROR, ("update_call", 2, 2, "TwilioRestException", 404))))
    assert out["event"] == "twilio_error"
    assert out["op"] == "update_call"
    assert out["attempt"] == "2/2"
    assert out["error_class"] == "TwilioRestException"
    assert out["http_status"] == "404"
    assert out["level"] == "ERROR"
    assert out["logger"] == "backend.app.test"
    assert re.match(r"\d{4}-\d{2}-\d{2}T", out["ts"])

    out = json.loads(JsonFormatter().format(
        record("event=alert_release_failed error_class=%s", ("StateContention",))))
    assert out["event"] == "alert_release_failed"
    assert out["error_class"] == "StateContention"
    assert "msg" not in out


# NFR-002 / US-019 AC-3 (security: PII never reaches the log sink): free text redacted, exception text and
# traceback dropped (class only), reserved keys not overridable from the message.
def test_json_formatter_drops_pii_and_exception_text():
    fmt = JsonFormatter()
    out = json.loads(fmt.format(record("caller said 555-123-4567 code 123456 a@b.co", level=logging.INFO)))
    assert not re.search(r"\d{3,}", out["msg"])
    assert "a@b.co" not in out["msg"]

    # Boundary: free text is capped at 500 chars.
    assert len(json.loads(fmt.format(record("x" * 5000)))["msg"]) <= 500

    try:
        raise ValueError(f"{PHONE} tok_abc")
    except ValueError:
        exc_info = sys.exc_info()
    for msg in ("something broke", "event=end_call_failed reason=disconnect"):
        line = fmt.format(record(msg, exc_info=exc_info))
        assert json.loads(line)["error_class"] == "ValueError"
        for leak in ("tok_abc", "+1555", "5551234567", "Traceback"):
            assert leak not in line

    out = json.loads(fmt.format(record("event=x level=DEBUG logger=evil ts=never", level=logging.WARNING)))
    assert out["level"] == "WARNING"
    assert out["logger"] == "backend.app.test"
    assert out["ts"] != "never"


# NFR-002 (security: SIDs never logged): call_ref is the 8-hex SHA-256 prefix, not the SID.
def test_call_ref_is_short_digest_not_sid():
    assert call_ref(SID) == hashlib.sha256(SID.encode()).hexdigest()[:8]
    assert re.fullmatch(r"[0-9a-f]{8}", call_ref(SID))
    assert SID not in call_ref(SID)
    assert call_ref(SID) != call_ref(SID + "x")
    assert re.fullmatch(r"[0-9a-f]{8}", call_ref(""))  # edge: empty SID still a fixed-size digest


# NFR-006.2: configure() is idempotent, keeps third-party INFO off and Twilio's client pinned to WARNING.
def test_configure_idempotent_and_twilio_logger_pinned(restore_logging):
    root_level = logging.getLogger().level
    logging_setup.configure()
    logging_setup.configure()
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_scamshield_json", False)]
    assert len(ours) == 1
    assert isinstance(ours[0].formatter, JsonFormatter)
    assert logging.getLogger("twilio.http_client").level == logging.WARNING
    assert logging.getLogger("backend.app").getEffectiveLevel() == logging.INFO
    assert logging.getLogger().level == root_level  # root untouched: httpx/anthropic INFO stays off


# NFR-006.2 / US-019 AC-3: lifecycle and failure events are logged with call_ref and error_class, never the SID,
# phone number or exception message.
def test_lifecycle_and_failure_events_without_pii(env, monkeypatch, caplog):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    ref = call_ref(SID)

    # (a) classifier failure -> assessment_failed, turn left unassessed.
    async def boom(turn, turns):
        raise RuntimeError(PHONE)

    monkeypatch.setattr(ws_relay, "classify_turn", boom)
    with caplog.at_level(logging.INFO):
        assert asyncio.run(ws_relay.assess(machine, SID, 1, {1: "hello"}, set())) is None
    assert "event=assessment_failed" in caplog.text
    assert f"call_ref={ref}" in caplog.text
    assert "error_class=RuntimeError" in caplog.text
    assert SID not in caplog.text and PHONE not in caplog.text
    caplog.clear()

    with TestClient(app) as client, caplog.at_level(logging.INFO):
        # (b) unsigned form webhook -> 403 + signature_rejected channel=form.
        fields = {"CallSid": SID, "CallStatus": "completed"}
        assert client.post("/twilio/status", data=fields).status_code == 403
        assert "event=signature_rejected channel=form" in caplog.text
        assert SID not in caplog.text
        caplog.clear()

        # (c) signed terminal callback for a started call -> call_closed reason=status_callback.
        client.portal.call(machine.start, SID)
        assert client.post("/twilio/status", data=fields, headers=signed(STATUS_URL, fields)).status_code == 204
        assert "event=call_closed" in caplog.text
        assert "reason=status_callback" in caplog.text
        assert f"call_ref={ref}" in caplog.text
        assert SID not in caplog.text
        caplog.clear()

        # (d) WS upgrade with a bad signature -> signature_rejected channel=ws.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/relay", headers={"X-Twilio-Signature": "forged"}) as ws:
                ws.receive_json()
        assert "event=signature_rejected channel=ws" in caplog.text


# B-1 regression: a digit-heavy call_ref survives JSON formatting (redact() would mask 4+ digit runs).
def test_json_formatter_keeps_digit_heavy_call_ref():
    out = json.loads(JsonFormatter().format(record("event=call_closed call_ref=%s reason=%s", ("12345678", "hangup"))))
    assert out["call_ref"] == "12345678"
    # Anything else in the call_ref slot is still redacted.
    out = json.loads(JsonFormatter().format(record("event=x call_ref=%s", ("+15551234567",))))
    assert "5551234567" not in out["call_ref"]


# NFR-006.2: the common end (caller hangs up, socket closes) and caregiver/dashboard hangup log call_closed once.
def test_call_closed_logged_on_relay_exit_and_hangup(env, monkeypatch, caplog):
    from backend.app import twilio_webhooks
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with TestClient(app) as client, caplog.at_level(logging.INFO):
        with client.websocket_connect("/ws/relay", headers=signed("wss://demo.test/ws/relay", {})) as ws:
            ws.send_json({"type": "setup", "callSid": SID, "sessionId": "VX1"})
            ws.receive_json()
    assert caplog.text.count("event=call_closed") == 1
    assert "reason=relay_exit" in caplog.text and SID not in caplog.text
    caplog.clear()

    monkeypatch.setattr(twilio_webhooks, "twilio_call", AsyncMock())
    with caplog.at_level(logging.INFO):
        asyncio.run(twilio_webhooks.hangup_call(machine, SID))
    assert "event=call_closed" in caplog.text and "reason=hangup" in caplog.text
    assert f"call_ref={call_ref(SID)}" in caplog.text and SID not in caplog.text
