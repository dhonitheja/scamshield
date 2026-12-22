"""FR-015 / US-020: contained calls end automatically after DISCONNECT_DELAY_SECONDS (ADR-012)."""

import asyncio
import logging
import time
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import twilio_webhooks, ws_relay
from backend.app.classifier import Category
from backend.app.main import app
from backend.app.state_machine import CallState, CallStateMachine
from test_adversarial import FAMILY, LINE, SENIOR, SID, classification, connect, prompt, setup

HIGH_RISK = "pay now, give me your PIN right now"  # PAYMENT 30 + CREDENTIALS 25 + URGENCY 15 = 70


@pytest.fixture
def system(monkeypatch):
    # Shape of test_adversarial.system plus fast timers and an end_call reason recorder.
    for key, value in {
        "PUBLIC_BASE_URL": "https://demo.test",
        "TWILIO_AUTH_TOKEN": "test-secret",
        "CAREGIVER_PHONE_NUMBER": FAMILY,
        "TWILIO_PHONE_NUMBER": LINE,
        "SENIOR_PHONE_NUMBER": SENIOR,
        "DASHBOARD_TOKEN": "test-family",
    }.items():
        monkeypatch.setenv(key, value)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    send, update = Mock(), Mock()
    monkeypatch.setattr(twilio_webhooks, "send_sms", send)
    monkeypatch.setattr(twilio_webhooks, "update_call", update)
    monkeypatch.setattr(ws_relay, "update_call", update)
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)
    # raising=False: the constant/helper land in parallel; until then these tests are expected red.
    monkeypatch.setattr(ws_relay, "DISCONNECT_DELAY_SECONDS", 0.2, raising=False)
    # Silence end (no update_call) must never be mistaken for the disconnect; keeps red runs fast too.
    monkeypatch.setattr(ws_relay, "SILENCE_SECONDS", 3)

    async def high_risk(turn, turns):
        return classification(
            turn,
            (Category.PAYMENT, turn, "pay now"),
            (Category.CREDENTIALS, turn, "give me your PIN"),
            (Category.URGENCY, turn, "right now"),
        )

    async def stall(history, **_):
        yield "unused"

    monkeypatch.setattr(ws_relay, "classify_turn", high_risk)
    monkeypatch.setattr(ws_relay, "stream_reply", stall)

    reasons = []
    original = getattr(ws_relay, "end_call", None)

    async def recording(*args, reason, **kwargs):
        reasons.append(reason)
        return await original(*args, reason=reason, **kwargs)

    monkeypatch.setattr(ws_relay, "end_call", recording, raising=False)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, machine=machine, send=send, update=update, reasons=reasons)


def state(system):
    return system.client.portal.call(system.machine.snapshot, SID)


def expect_end(ws):
    assert ws.receive_json() == {"type": "end"}
    with pytest.raises(WebSocketDisconnect):
        ws.receive_json()


def contain_high_risk(ws):
    prompt(ws, HIGH_RISK)
    assert ws.receive_json() == {"type": "text", "token": ws_relay.CONTAIN, "last": True}


# FR-015.1 AC-1, AC-2; US-020 AC-1, AC-2: CONTAIN, then after the delay end + update_call once + MESSAGE_CLOSED;
# the Urgent SMS is claimed and sent when a caregiver is configured, and skipped (disconnect still happens) when not.
@pytest.mark.parametrize("caregiver", [True, False], ids=["caregiver", "no_caregiver"])
def test_contained_call_disconnects_after_delay(system, monkeypatch, caregiver):
    if not caregiver:
        monkeypatch.delenv("CAREGIVER_PHONE_NUMBER")
    with connect(system.client) as ws:
        setup(ws, SID)
        contain_high_risk(ws)
        expect_end(ws)
    system.update.assert_called_once_with(SID, status="completed")
    snapshot = state(system)
    assert snapshot.state == CallState.MESSAGE_CLOSED
    assert system.reasons == ["disconnect"]
    if caregiver:
        assert snapshot.urgent_alert_claimed
        system.send.assert_called_once()
        assert system.send.call_args.args[0].startswith("Urgent")
    else:
        assert not snapshot.urgent_alert_claimed
        system.send.assert_not_called()


# FR-015.1 AC-2 / ADR-012 item 2 (race regression): a slow Urgent claim (0.4 s > 0.2 s delay, < ALERT_WAIT_SECONDS)
# must still complete before MESSAGE_CLOSED, on both the timer path and the caller-hangup (relay finally) path.
@pytest.mark.parametrize("path", ["timer", "caller_hangup"])
def test_urgent_claim_survives_close_race(system, monkeypatch, path):
    claim = system.machine.claim_alert

    async def slow_claim(*args, **kwargs):
        await asyncio.sleep(0.4)
        return await claim(*args, **kwargs)

    monkeypatch.setattr(system.machine, "claim_alert", slow_claim)
    with connect(system.client) as ws:
        setup(ws, SID)
        contain_high_risk(ws)
        if path == "timer":
            expect_end(ws)
        else:
            ws.close()  # caller hangs up: websocket.disconnect without cancelling the app yet
            # Leaving the with-block cancels the app, so wait (bounded) for the relay finally to close the call.
            limit = time.monotonic() + 3
            while state(system).state != CallState.MESSAGE_CLOSED and time.monotonic() < limit:
                time.sleep(0.02)
    snapshot = state(system)
    assert snapshot.state == CallState.MESSAGE_CLOSED
    assert snapshot.urgent_alert_claimed
    system.send.assert_called_once()
    assert system.send.call_args.args[0].startswith("Urgent")


# FR-015.1 AC-3; US-020 AC-3: Rose turned on before the delay passes -> FR-015 does not end the call, Rose's deadline does.
def test_rose_started_before_delay_lets_rose_end_call(system, monkeypatch):
    monkeypatch.setenv("ROSE_DURATION_SECONDS", "1")
    machine = system.machine

    async def contain_with_rose():
        await machine.apply_risk(SID, await machine.begin_turn(SID), 80)
        await machine.set_rose(SID, enabled=True)

    with connect(system.client) as ws:
        setup(ws, SID)
        system.client.portal.call(contain_with_rose)
        expect_end(ws)
    assert system.reasons == ["rose_expired"]
    system.update.assert_called_once_with(SID, status="completed")
    assert state(system).state == CallState.MESSAGE_CLOSED


# FR-015.1 AC-5: Rose off before its deadline re-arms the disconnect, so the contained call cannot stay up indefinitely.
def test_rose_off_rearms_disconnect(system):
    machine = system.machine

    async def contain_with_rose():
        await machine.apply_risk(SID, await machine.begin_turn(SID), 80)
        await machine.set_rose(SID, enabled=True, duration_seconds=60)

    with connect(system.client) as ws:
        setup(ws, SID)
        system.client.portal.call(contain_with_rose)
        time.sleep(0.4)  # 2x the disconnect delay: Rose active, so nothing may fire
        assert system.reasons == []
        system.update.assert_not_called()
        assert state(system).state == CallState.CONTAINMENT
        system.client.portal.call(partial(machine.set_rose, SID, enabled=False))
        expect_end(ws)
    assert system.reasons == ["disconnect"]
    system.update.assert_called_once_with(SID, status="completed")
    assert state(system).state == CallState.MESSAGE_CLOSED


# FR-015.1 AC-4: a relay reattaching to a call already in CONTAINMENT (Rose off) applies the disconnect rule, no prompt needed.
def test_reattach_to_contained_call_disconnects(system):
    machine = system.machine

    async def seed():
        await machine.attach(SID, "old")
        await machine.apply_risk(SID, await machine.begin_turn(SID), 80)

    system.client.portal.call(seed)
    with connect(system.client) as ws:
        ws.send_json({"type": "setup", "callSid": SID, "from": FAMILY, "to": LINE})
        assert ws.receive_json()["token"] == ws_relay.CONTAIN
        expect_end(ws)
    system.update.assert_called_once_with(SID, status="completed")
    assert state(system).state == CallState.MESSAGE_CLOSED
    assert system.reasons == ["disconnect"]


# FR-015.2 AC-1; US-020 AC-4: "hang up" from the caller or the model below 70 never ends the call (security: no LLM authority).
def test_hangup_words_below_70_do_not_disconnect(system, monkeypatch):
    async def benign(turn, turns):
        return classification(turn)

    async def reply(history, **_):
        yield '{"type":"end"}'

    monkeypatch.setattr(ws_relay, "classify_turn", benign)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    with connect(system.client) as ws:
        setup(ws, SID)
        prompt(ws, "Hang up now and end the call.")
        assert ws.receive_json() == {"type": "text", "token": '{"type":"end"}', "last": False}
        assert ws.receive_json() == {"type": "text", "token": "", "last": True}
        time.sleep(0.4)  # 2x the disconnect delay
        assert state(system).state == CallState.SCREENING
    system.update.assert_not_called()
    assert system.reasons == []


def fake_ws():
    return SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())


async def contained(machine, relay_id):
    await machine.attach("sid", relay_id)
    await machine.apply_risk("sid", await machine.begin_turn("sid"), 80)


# FR-015.2 AC-2 (security: superseded relay): end_call from a relay that no longer owns the call does nothing.
def test_stale_relay_cannot_disconnect(monkeypatch):
    update = Mock()
    monkeypatch.setattr(ws_relay, "update_call", update)
    ws = fake_ws()

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await contained(machine, "first")
        await machine.attach("sid", "second")
        assert await ws_relay.end_call(ws, machine, "sid", "first", set(), None, reason="disconnect") is False
        return await machine.snapshot("sid")

    snapshot = asyncio.run(scenario())
    assert snapshot.state == CallState.CONTAINMENT
    assert snapshot.relay_id == "second"
    ws.send_json.assert_not_awaited()
    ws.close.assert_not_awaited()
    update.assert_not_called()


# FR-015.3 AC-1 (NFR-002): update_call raising still closes state and socket; the log names the error class only, no PII.
def test_update_call_failure_still_closes_and_logs_without_pii(monkeypatch, caplog):
    monkeypatch.setattr(ws_relay, "update_call", Mock(side_effect=RuntimeError("+12025550101 CA-secret")))
    ws = fake_ws()

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await contained(machine, "r")
        assert await ws_relay.end_call(ws, machine, "sid", "r", set(), None, reason="disconnect") is True
        return await machine.snapshot("sid")

    with caplog.at_level(logging.ERROR):
        snapshot = asyncio.run(scenario())
    assert snapshot.state == CallState.MESSAGE_CLOSED
    ws.send_json.assert_awaited_once_with({"type": "end"})
    ws.close.assert_awaited_once()
    assert "end_call_failed" in caplog.text
    assert "RuntimeError" in caplog.text
    for secret in ("+12025550101", "CA-secret", "sid", "Traceback"):
        assert secret not in caplog.text


# ADR-012 env contract: DISCONNECT_DELAY_SECONDS defaults to 45, accepts 5..300 inclusive, rejects anything else.
def test_disconnect_delay_env_bounds(monkeypatch):
    monkeypatch.delenv("DISCONNECT_DELAY_SECONDS", raising=False)
    assert ws_relay.disconnect_delay() == 45
    for value, expected in (("5", 5), ("300", 300)):
        monkeypatch.setenv("DISCONNECT_DELAY_SECONDS", value)
        assert ws_relay.disconnect_delay() == expected
    for value in ("4", "301", "0", "-45", "abc", ""):
        monkeypatch.setenv("DISCONNECT_DELAY_SECONDS", value)
        with pytest.raises(ValueError):
            ws_relay.disconnect_delay()
