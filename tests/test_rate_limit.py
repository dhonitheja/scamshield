import logging

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import rate_limit
from backend.app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-secret")
    monkeypatch.setattr(rate_limit, "LIMITS", {"/twilio/": 2, "/api/": 2, "/ws/": 1})
    return TestClient(app)


def test_http_over_limit_gets_429_with_retry_after(client):
    assert all(client.get("/api/calls").status_code != 429 for _ in range(2))  # counted even when refused
    over = client.get("/api/calls")
    assert over.status_code == 429 and over.headers["retry-after"] == "60"
    assert client.post("/twilio/status").status_code != 429  # groups are counted separately


def test_health_probes_are_never_limited(client):
    assert all(client.get("/healthz").status_code == 200 for _ in range(10))


def test_websocket_handshake_is_limited(client, caplog):
    caplog.set_level(logging.WARNING, logger="backend.app.rate_limit")
    for _ in range(2):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/relay") as ws:  # unsigned: the first is refused by the app
                ws.receive_json()
    limited = [r.getMessage() for r in caplog.records if r.name == "backend.app.rate_limit"]
    assert limited == ["event=rate_limited group=ws"]  # first refused by the signature check, second by the limit


def test_window_rollover_and_memory_bound(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rate_limit, "MAX_KEYS", 2)
    assert rate_limit.allowed("a", "/api/", 1) and not rate_limit.allowed("a", "/api/", 1)
    assert rate_limit.allowed("b", "/api/", 1)
    # Table full: a new client passes uncounted (fail open), so address rotation can't lock out Twilio.
    assert rate_limit.allowed("c", "/api/", 1) and rate_limit.allowed("c", "/api/", 1)
    assert len(rate_limit._counts) == 2 and not rate_limit.allowed("a", "/api/", 1)  # known clients still limited
    clock[0] += rate_limit.WINDOW_SECONDS
    assert rate_limit.allowed("a", "/api/", 1) and rate_limit.allowed("c", "/api/", 1)
