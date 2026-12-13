import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient

from backend.app import dashboard_api as api
from backend.app.classifier import Category, Signal
from backend.app.main import app
from backend.app.security import redact
from backend.app.state_machine import CallSnapshot, CallStateMachine


@pytest.fixture
def dashboard(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "family-secret")
    machine = CallStateMachine(FakeRedis())
    app.dependency_overrides[api.get_machine] = lambda: machine
    try:
        with TestClient(app, headers={"Authorization": "Bearer family-secret"}) as client:
            yield client, machine
    finally:
        app.dependency_overrides.pop(api.get_machine)


@pytest.mark.parametrize(
    "path,method",
    [
        ("/events", "get"),
        ("/calls/A/token", "post"),
        ("/calls/A/transfer", "post"),
        ("/calls/A/hangup", "post"),
        ("/calls/A/rose", "post"),
    ],
)
def test_dashboard_auth_precedes_actions(dashboard, path, method):
    client, _ = dashboard
    assert getattr(client, method)("/api" + path, headers={"Authorization": ""}).status_code == 401


def test_auth_fails_closed_and_cursor_validation(dashboard, monkeypatch):
    client, _ = dashboard
    assert client.get("/api/events", headers={"Last-Event-ID": "abc"}).status_code == 400
    monkeypatch.delenv("DASHBOARD_TOKEN")
    assert client.get("/api/events").status_code == 401


def test_redacted_stream_and_resume():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        snapshot = CallSnapshot(current_risk=15, peak_risk=75, turn_id=2)
        signal = Signal(category=Category.CREDENTIALS, turn_id=2, quote="code 12 34 56")
        for role in ("user", "assistant"):
            await api.publish_call(
                machine,
                "A",
                snapshot,
                transcript={"role": role, "text": "code 12 34 56, email a@bank.example"},
                evidence=[signal],
            )
        stream = api.stream_events(machine.redis, "0-0")
        first = await anext(stream)
        await stream.aclose()
        cursor = first.splitlines()[0].removeprefix("id: ")
        resumed = api.stream_events(machine.redis, cursor)
        second = await anext(resumed)
        await resumed.aclose()
        payload = json.loads(second.split("data: ")[1])
        assert payload["transcript"] == {"role": "assistant", "text": "code [redacted], email [redacted]"}
        assert payload["evidence"][0]["quote"] == "code [redacted]"
        assert (payload["current_risk"], payload["peak_risk"]) == (15, 75)
        assert "12 34 56" not in repr(await machine.redis.xrange(api.STREAM))

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "private", ["123-45-6789", "4111 1111 1111 1111", "9821", "12345678", "123456789012", "(312) 555-0123"]
)
def test_redaction(private):
    assert redact(f"Number {private}.") == "Number [redacted]."


def test_hangup_bound_and_single_use(dashboard, monkeypatch):
    client, machine = dashboard
    monkeypatch.setattr(machine, "snapshot", AsyncMock(return_value=CallSnapshot()), raising=False)
    finish = AsyncMock()
    monkeypatch.setattr(api.twilio_webhooks, "hangup_call", finish, raising=False)
    response = client.post("/api/calls/A/token", json={"action": "hangup"})
    assert response.headers["Cache-Control"] == "no-store"
    credential = response.json()
    assert client.post("/api/calls/B/hangup", json=credential).status_code == 409
    assert client.post("/api/calls/A/hangup", json=credential).status_code == 204
    assert client.post("/api/calls/A/hangup", json=credential).status_code == 409
    finish.assert_awaited_once_with(machine, "A")


def test_transfer_checks_eligible_state(dashboard):
    client, _ = dashboard
    assert client.post("/api/calls/unknown/token", json={"action": "transfer"}).status_code == 404


def test_rose_control_and_rejection(dashboard, monkeypatch):
    client, machine = dashboard
    change = AsyncMock(side_effect=[CallSnapshot(), ValueError("Closed")])
    monkeypatch.setattr(machine, "set_rose", change, raising=False)
    assert client.post("/api/calls/A/rose", json={"enabled": True}).status_code == 204
    assert client.post("/api/calls/A/rose", json={"enabled": False}).status_code == 409
