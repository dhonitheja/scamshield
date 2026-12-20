import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from backend.app import coach_spike
from backend.app.main import app

URL = "https://demo.test/twilio/coach"
WS = "wss://demo.test/ws/coach"
FORM = {"CallSid": "CA" + "1" * 32}


def sign(url, fields=None):
    return {"X-Twilio-Signature": RequestValidator("test-secret").compute_signature(url, fields or {})}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-secret")
    monkeypatch.delenv("COACH_SPIKE", raising=False)
    return TestClient(app)


def test_off_by_default(client):
    assert client.post("/twilio/coach", data=FORM, headers=sign(URL, FORM)).status_code == 404
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws/coach", headers=sign(WS)):
        pass


def test_unsigned_webhook_rejected(client, monkeypatch):
    monkeypatch.setenv("COACH_SPIKE", "1")
    assert client.post("/twilio/coach", data=FORM).status_code == 403


def test_twiml_connects_conversation_relay(client, monkeypatch):
    monkeypatch.setenv("COACH_SPIKE", "1")
    body = client.post("/twilio/coach", data=FORM, headers=sign(URL, FORM)).text
    assert f'url="{WS}"' in body and "ConversationRelay" in body


def test_ws_whispers_and_never_stores_what_it_hears(client, monkeypatch, caplog):
    monkeypatch.setenv("COACH_SPIKE", "1")
    caplog.set_level("INFO")
    with client.websocket_connect("/ws/coach", headers=sign(WS)) as ws:
        ws.send_json({"type": "setup", "callSid": "CA" + "1" * 32})
        assert ws.receive_json()["token"] == coach_spike.WHISPER
        ws.send_json({"type": "prompt", "voicePrompt": "my secret words", "last": True})
        monkeypatch.setattr(coach_spike, "MAX_SECONDS", 0)  # next loop turn ends the session
        ws.send_json({"type": "prompt", "voicePrompt": "more", "last": True})
        assert ws.receive_json() == {"type": "end"}
    assert "secret" not in caplog.text and "coach_heard" in caplog.text


def test_ws_rejects_bad_signature(client, monkeypatch):
    monkeypatch.setenv("COACH_SPIKE", "1")
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/coach", headers={"X-Twilio-Signature": "bad"}),
    ):
        pass
