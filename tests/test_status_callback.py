"""FR-014 / US-018: signed Twilio status callbacks close call state (ADR-013, PLAN-003)."""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from starlette.websockets import WebSocketDisconnect

from backend.app import dashboard_api, events, twilio_webhooks, ws_relay
from backend.app.main import app
from backend.app.state_machine import CallState, CallStateMachine
from test_adversarial import FAMILY, LINE, SID, classification, connect, setup, signed

URL = "https://demo.test/twilio/status"
TERMINAL = ["completed", "failed", "busy", "no-answer", "canceled"]


@pytest.fixture
def system(monkeypatch):
    # Shape of test_adversarial.system plus a fast control poll.
    for key, value in {
        "PUBLIC_BASE_URL": "https://demo.test",
        "TWILIO_AUTH_TOKEN": "test-secret",
        "CAREGIVER_PHONE_NUMBER": FAMILY,
        "TWILIO_PHONE_NUMBER": LINE,
    }.items():
        monkeypatch.setenv(key, value)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    send, update = Mock(), Mock()
    monkeypatch.setattr(twilio_webhooks, "send_sms", send)
    monkeypatch.setattr(twilio_webhooks, "update_call", update)
    monkeypatch.setattr(ws_relay, "update_call", update)
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)
    # A reprompt (not a disconnect) would surface first if the relay failed to exit; keeps red runs fast.
    monkeypatch.setattr(ws_relay, "SILENCE_SECONDS", 2)

    async def benign(turn, turns):
        return classification(turn)

    async def reply(history, **_):
        yield "unused"

    monkeypatch.setattr(ws_relay, "classify_turn", benign)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    with TestClient(app) as client:
        call = client.portal.call
        yield SimpleNamespace(
            client=client,
            machine=machine,
            redis=machine.redis,
            send=send,
            update=update,
            call=call,
            state=lambda sid=SID: call(machine.snapshot, sid),
        )


def status(client, sid, call_status, signed_ok=True):
    fields = {"CallStatus": call_status} if sid is None else {"CallSid": sid, "CallStatus": call_status}
    return client.post("/twilio/status", data=fields, headers=signed(URL, fields) if signed_ok else {})


def closing_events(system, sid=SID):
    entries = system.call(system.redis.xrange, events.STREAM)
    payloads = [json.loads(fields.get(b"event", fields.get("event"))) for _, fields in entries]
    return sum(p["callSid"] == sid and p["state"] == "MESSAGE_CLOSED" for p in payloads)


def stream_len(system):
    return system.call(system.redis.xlen, events.STREAM)


async def awaiting_approval(machine, sid=SID):
    await machine.start(sid)
    await machine.apply_risk(sid, await machine.begin_turn(sid), 40)
    return await machine.issue_approval(sid)


# FR-014.2 AC-1, AC-2; FR-014.3 AC-1; US-018 AC-1: every terminal status closes the call, revokes the outstanding
# approval and publishes exactly one closing event; the repeat returns 204 and leaves state unchanged.
@pytest.mark.parametrize("call_status", TERMINAL)
def test_terminal_callback_closes_revokes_and_publishes_once(system, call_status):
    token = system.call(awaiting_approval, system.machine)
    assert system.state().state == CallState.AWAITING_APPROVAL
    assert status(system.client, SID, call_status).status_code == 204
    first = system.state()
    assert first.state == CallState.MESSAGE_CLOSED
    assert not first.rose_active
    assert closing_events(system) == 1
    assert status(system.client, SID, call_status).status_code == 204
    assert system.state() == first
    assert closing_events(system) == 1
    assert system.call(lambda: system.machine.approve_transfer(SID, token, authenticated=True)) is False
    assert system.state().state == CallState.MESSAGE_CLOSED
    system.update.assert_not_called()
    system.send.assert_not_called()


# FR-014.2 AC-3 (security: signed noise must not create Redis keys): unknown, empty and absent CallSid -> 204,
# no state key written, no dashboard event.
@pytest.mark.parametrize("sid", ["CA-unknown", "", "   ", None], ids=["unknown", "empty", "blank", "absent"])
def test_unknown_or_missing_sid_creates_no_state(system, sid):
    assert status(system.client, sid, "completed").status_code == 204
    with pytest.raises(KeyError):
        system.state("CA-unknown")
    keys = system.call(system.redis.keys, "*")
    assert not [k for k in keys if (k.decode() if isinstance(k, bytes) else k).endswith(":state")]
    assert stream_len(system) == 0


# FR-014.3 AC-2: non-terminal (and case-variant / empty) statuses change nothing: state, token and stream intact.
@pytest.mark.parametrize(
    "call_status", ["initiated", "ringing", "in-progress", "queued", "Completed", "COMPLETED", " completed", ""]
)
def test_non_terminal_statuses_change_nothing(system, call_status):
    token = system.call(awaiting_approval, system.machine)
    before = system.state()
    assert status(system.client, SID, call_status).status_code == 204
    assert system.state() == before
    assert stream_len(system) == 0
    assert system.call(lambda: system.machine.approve_transfer(SID, token, authenticated=True)) is True


# FR-014.1 AC-1; NFR-001 (security: forged callback): unsigned, tampered-status and tampered-SID posts get 403
# and never reach the handler.
def test_status_rejects_unsigned_and_tampered(system):
    token = system.call(awaiting_approval, system.machine)
    before = system.state()
    assert status(system.client, SID, "completed", signed_ok=False).status_code == 403
    signed_progress = signed(URL, {"CallSid": SID, "CallStatus": "in-progress"})
    assert (
        system.client.post(
            "/twilio/status", data={"CallSid": SID, "CallStatus": "completed"}, headers=signed_progress
        ).status_code
        == 403
    )
    signed_other = signed(URL, {"CallSid": "CA-other", "CallStatus": "completed"})
    assert (
        system.client.post(
            "/twilio/status", data={"CallSid": SID, "CallStatus": "completed"}, headers=signed_other
        ).status_code
        == 403
    )
    assert (
        system.client.post(
            "/twilio/status", data={"CallSid": SID, "CallStatus": "completed"}, headers={"X-Twilio-Signature": "forged"}
        ).status_code
        == 403
    )
    assert system.state() == before
    assert stream_len(system) == 0
    assert system.call(lambda: system.machine.approve_transfer(SID, token, authenticated=True)) is True


# FR-012 regression / CS-007 change 1: STREAM and publish_call live in events.py; every old import path resolves
# to the same objects, and dashboard_api.stream_events still exists.
def test_events_module_reexported():
    assert events.STREAM == "scamshield:dashboard:events"
    assert dashboard_api.STREAM is events.STREAM
    assert dashboard_api.publish_call is events.publish_call
    assert ws_relay.publish_call is events.publish_call
    assert getattr(twilio_webhooks, "publish_call", None) is events.publish_call
    assert callable(dashboard_api.stream_events)


async def contain(machine, rose):
    await machine.apply_risk(SID, await machine.begin_turn(SID), 75)
    if rose:
        await machine.set_rose(SID, enabled=True, duration_seconds=60)


# US-018 AC-1; FR-014.2 AC-1; ADR-012/013 single publish: a terminal callback while the relay is live (screening,
# contained with the disconnect timer armed, or Rose active) makes the relay exit silently on its next poll:
# no end frame, no update_call, Rose cleared, and the relay finally does not publish a second closing event.
@pytest.mark.parametrize("mode", ["screening", "contained", "rose"])
def test_terminal_callback_ends_live_relay_without_duplicate_event(system, mode):
    with connect(system.client) as ws:
        setup(ws, SID)
        if mode != "screening":
            system.call(contain, system.machine, mode == "rose")
            assert system.state().rose_active is (mode == "rose")
        assert status(system.client, SID, "completed").status_code == 204
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()  # any frame here (end, reprompt, text) fails the test
    snapshot = system.state()
    assert snapshot.state == CallState.MESSAGE_CLOSED
    assert snapshot.relay_id is None
    assert not snapshot.rose_active
    assert closing_events(system) == 1
    system.update.assert_not_called()


# ADR-013 single publish (reverse ordering): the relay finally closes and publishes first; a later terminal
# callback sees MESSAGE_CLOSED and neither writes nor publishes again.
def test_callback_after_relay_closed_does_not_republish(system):
    with connect(system.client) as ws:
        setup(ws, SID)
        ws.close()  # caller hangs up; relay finally closes the call and publishes
        for _ in range(150):  # bounded wait (<= 3 s) for the finally, as in test_disconnect
            if system.state().state == CallState.MESSAGE_CLOSED:
                break
            time.sleep(0.02)
    closed = system.state()
    assert closed.state == CallState.MESSAGE_CLOSED
    assert closing_events(system) == 1
    assert status(system.client, SID, "completed").status_code == 204
    assert system.state() == closed
    assert closing_events(system) == 1
    system.update.assert_not_called()


# FR-014.2 / ADR-016 (resource bounds; review W-2): a Redis failure on the terminal path surfaces as 500 rather
# than a false 204, and the per-request Redis client is still closed (no connection leak).
def test_terminal_callback_redis_error_returns_500_and_closes_client(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-secret")
    machine = SimpleNamespace(close_message=AsyncMock(side_effect=RedisError("down")), aclose=AsyncMock())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert status(client, SID, "completed").status_code == 500
    machine.close_message.assert_awaited_once_with(SID, external=True)
    machine.aclose.assert_awaited_once()  # NFR-004.4: ownership-aware close (PLAN-005)
