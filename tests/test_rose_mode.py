import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from backend.app import state_machine, ws_relay
from backend.app.classifier import Classification, POLICY_VERSION
from backend.app.main import app
from backend.app.state_machine import CallStateMachine


async def containment(machine):
    await machine.attach("A", "relay")
    await machine.apply_risk("A", await machine.begin_turn("A"), 75)


def test_default_deadline_reconnect_reenable_and_hard_max(monkeypatch):
    now = [1000]
    monkeypatch.setattr(state_machine, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.delenv("ROSE_DURATION_SECONDS", raising=False)

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await containment(machine)
        started = await machine.set_rose("A", enabled=True)
        assert started.rose_deadline == 1060
        now[0] = 1030
        assert (await machine.attach("A", "replacement")).rose_deadline == 1060
        assert (await machine.set_rose("A", enabled=True)).rose_deadline == 1060
        assert not (await machine.set_rose("A", enabled=False)).rose_active
        assert (await machine.set_rose("A", enabled=True, duration_seconds=9999)).rose_deadline == 1060
        now[0] = 1060
        with pytest.raises(ValueError):
            await machine.set_rose("A", enabled=False)

    asyncio.run(scenario())


def test_rose_only_for_active_high_risk():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.attach("A", "relay")
        with pytest.raises(ValueError):
            await machine.set_rose("A", enabled=True)
        await containment(machine)
        await machine.close_message("A")
        with pytest.raises(ValueError):
            await machine.set_rose("A", enabled=True)

    asyncio.run(scenario())


def test_containment_agent_is_neutral_and_capped_at_60s():
    from backend.app import personas

    prompt = personas.CONTAINMENT_PROMPT.lower()
    for persona_word in ("rose", "grandma", "biscuit", "knitting", "neighbor"):
        assert persona_word not in prompt
    assert "no persona" in prompt and "never ask questions" in prompt
    assert state_machine.CONTAINMENT_MAX_SECONDS == 60


def test_deadline_ends_call_during_generation(monkeypatch):
    machine = CallStateMachine(FakeRedis())
    origin = "https://example.test"
    monkeypatch.setenv("PUBLIC_BASE_URL", origin)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("DASHBOARD_TOKEN", "family")
    monkeypatch.setenv("ROSE_DURATION_SECONDS", "1")
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)
    finish = Mock()
    monkeypatch.setattr(ws_relay, "update_call", finish)

    async def classify(turn, turns):
        return Classification(turn_id=turn, policy_version=POLICY_VERSION, signals=[], uncertainty_note="")

    async def talk(history, *, system):
        assert system == ws_relay.ROSE_PROMPT
        yield "May I ask"
        await asyncio.Event().wait()

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    monkeypatch.setattr(ws_relay, "stream_reply", talk)
    header = RequestValidator("secret").compute_signature("wss://example.test/ws/relay", {})
    with TestClient(app, headers={"Authorization": "Bearer family"}) as client:
        with client.websocket_connect("/ws/relay", headers={"X-Twilio-Signature": header}) as ws:
            ws.send_json({"type": "setup", "callSid": "A"})
            ws.receive_json()
            turn = client.portal.call(machine.begin_turn, "A")
            client.portal.call(machine.apply_risk, "A", turn, 80)
            assert client.post("/api/calls/A/rose", json={"enabled": True}).status_code == 204
            ws.send_json({"type": "prompt", "voicePrompt": "Hello", "last": True})
            assert ws.receive_json()["token"] == "May I ask"
            assert ws.receive_json() == {"type": "end"}
            from starlette.websockets import WebSocketDisconnect

            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        finish.assert_called_once_with("A", status="completed")
        assert client.portal.call(machine.snapshot, "A").state == "MESSAGE_CLOSED"


# FR-011.6 / IDEA §4 (10 min hard max): once the cumulative 600 s Rose budget is spent, re-enabling is refused,
# and invalid durations are rejected before any state change.
def test_rose_budget_exhausted_and_invalid_duration_refused(monkeypatch):
    now = [1000]
    monkeypatch.setattr(state_machine, "time", SimpleNamespace(time=lambda: now[0]))

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await containment(machine)
        for bad in (0, -5, 1.5, "60"):
            with pytest.raises(ValueError, match="Invalid Rose duration"):
                await machine.set_rose("A", enabled=True, duration_seconds=bad)
        assert (await machine.set_rose("A", enabled=True, duration_seconds=300)).rose_deadline == 1060
        now[0] = 1030
        assert not (await machine.set_rose("A", enabled=False)).rose_active
        now[0] = 1060  # 600 s after the first start: budget spent
        with pytest.raises(ValueError, match="Rose time limit reached"):
            await machine.set_rose("A", enabled=True)
        assert not (await machine.snapshot("A")).rose_active

    asyncio.run(scenario())


# Rose keeps a scammer talking: every caller turn gets a Rose reply, the call stays open, and each model call sees
# Rose's earlier lines (so the prompt's "never reuse a stall" rule has something to check against).
def test_rose_keeps_caller_engaged_across_turns(monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("DASHBOARD_TOKEN", "family")
    monkeypatch.setenv("ROSE_DURATION_SECONDS", "120")
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)
    finish = Mock()
    monkeypatch.setattr(ws_relay, "update_call", finish)
    seen = []
    lines = iter(["Oh my, a gift card?", "Biscuit is on the keyboard, dear.", "Now where were we?"])

    async def classify(turn, turns):
        return Classification(turn_id=turn, policy_version=POLICY_VERSION, signals=[], uncertainty_note="")

    async def talk(history, *, system):
        assert system == ws_relay.ROSE_PROMPT
        seen.append([turn["content"] for turn in history if turn["role"] == "assistant"])
        yield next(lines)

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    monkeypatch.setattr(ws_relay, "stream_reply", talk)
    header = RequestValidator("secret").compute_signature("wss://example.test/ws/relay", {})
    with TestClient(app, headers={"Authorization": "Bearer family"}) as client:
        with client.websocket_connect("/ws/relay", headers={"X-Twilio-Signature": header}) as ws:
            ws.send_json({"type": "setup", "callSid": "A"})
            ws.receive_json()
            turn = client.portal.call(machine.begin_turn, "A")
            client.portal.call(machine.apply_risk, "A", turn, 80)
            assert client.post("/api/calls/A/rose", json={"enabled": True}).status_code == 204
            spoken = []
            for words in ("Buy gift cards now", "Read me the numbers", "Hurry, the police are coming"):
                ws.send_json({"type": "prompt", "voicePrompt": words, "last": True})
                spoken.append(ws.receive_json()["token"])
                assert ws.receive_json()["last"] is True
            assert spoken == ["Oh my, a gift card?", "Biscuit is on the keyboard, dear.", "Now where were we?"]
        assert len(set(spoken)) == 3
        assert seen[0] == [ws_relay.GREETING]
        assert seen[2][-2:] == spoken[:2]  # Rose sees what she already said
        finish.assert_not_called()  # the caller was never hung up on while Rose was active
