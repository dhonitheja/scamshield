"""Fallback B (ADR-020): senior safety text on a cold transfer, and the caregiver's dashboard Contain."""

import asyncio
from unittest.mock import Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient

from backend.app import dashboard_api as api
from backend.app import twilio_webhooks as hooks
from backend.app.main import app
from backend.app.state_machine import CallStateMachine


@pytest.fixture
def env(monkeypatch):
    for key, value in {
        "PUBLIC_BASE_URL": "https://example.test",
        "TWILIO_PHONE_NUMBER": "+14155550001",
        "CAREGIVER_PHONE_NUMBER": "+14155550002",
        "SENIOR_PHONE_NUMBER": "+14155550003",
        "SENIOR_TRANSFER_SMS": "1",
        "DASHBOARD_TOKEN": "family-secret",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("WHISPER_BRIDGE", raising=False)
    sent = {"senior": Mock(), "caregiver": Mock(), "update": Mock()}
    monkeypatch.setattr(hooks, "send_senior_sms", sent["senior"])
    monkeypatch.setattr(hooks, "send_sms", sent["caregiver"])
    monkeypatch.setattr(hooks, "update_call", sent["update"])
    return sent


async def transferred(machine, sid, risk):
    await machine.start(sid)
    turn = await machine.begin_turn(sid)
    await machine.apply_risk(sid, turn, risk)
    await hooks.transfer_call(machine, sid, await machine.issue_approval(sid))


@pytest.mark.parametrize(("risk", "template"), [(10, "clear"), (45, "review")])
def test_cold_transfer_texts_the_senior_a_fixed_line(env, risk, template):
    machine = CallStateMachine(FakeRedis())
    asyncio.run(transferred(machine, "CA1", risk))
    env["senior"].assert_called_once_with(hooks.SENIOR_NOTICE[template])


def test_senior_text_is_off_by_default_and_failure_keeps_the_transfer(env, monkeypatch):
    monkeypatch.delenv("SENIOR_TRANSFER_SMS")
    asyncio.run(transferred(CallStateMachine(FakeRedis()), "CA1", 10))
    env["senior"].assert_not_called()

    monkeypatch.setenv("SENIOR_TRANSFER_SMS", "1")
    env["senior"].side_effect = RuntimeError("sms down")

    async def verify_transfer():
        machine = CallStateMachine(FakeRedis())
        await transferred(machine, "CA2", 10)
        assert (await machine.snapshot("CA2")).state == "APPROVED_TRANSFER"

    asyncio.run(verify_transfer())


@pytest.mark.parametrize("code", ["te", "hi", "es"])
@pytest.mark.parametrize(("risk", "band"), [(10, "clear"), (45, "review")])
def test_localized_notice(env, monkeypatch, code, risk, band):
    from backend.app.languages import COPY

    monkeypatch.setenv("SENIOR_LANGUAGE", code)
    asyncio.run(transferred(CallStateMachine(FakeRedis()), "CA1", risk))
    env["senior"].assert_called_once_with(COPY[code][band])


def test_bridge_mode_sends_no_senior_text(env, monkeypatch):
    monkeypatch.setenv("WHISPER_BRIDGE", "1")
    asyncio.run(transferred(CallStateMachine(FakeRedis()), "CA1", 10))
    env["senior"].assert_not_called()


@pytest.fixture
def dashboard(env):
    machine = CallStateMachine(FakeRedis())
    app.dependency_overrides[api.get_machine] = lambda: machine
    try:
        with TestClient(app, headers={"Authorization": "Bearer family-secret"}) as client:
            yield client, machine
    finally:
        app.dependency_overrides.pop(api.get_machine)


def credential(client, action, sid="CA1"):
    return client.post(f"/api/calls/{sid}/token", json={"action": action}).json()


def test_contain_reports_unconfirmed_redirect_and_keeps_transfer_locked(dashboard, env):
    client, machine = dashboard
    client.portal.call(transferred, machine, "CA1", 10)
    env["update"].side_effect = RuntimeError("provider unavailable")
    token = credential(client, "contain")
    assert client.post("/api/calls/CA1/contain", json=token).status_code == 502
    assert client.portal.call(machine.snapshot, "CA1").state == "CONTAINMENT"
    assert client.post("/api/calls/CA1/contain", json=token).status_code == 409


def test_contain_pulls_a_bridged_caller_back_once(dashboard, env):
    client, machine = dashboard
    client.portal.call(transferred, machine, "CA1", 10)
    env["update"].reset_mock()
    token = credential(client, "contain")
    assert client.post("/api/calls/CA1/contain", json=token).status_code == 204
    snapshot = client.portal.call(machine.snapshot, "CA1")
    assert snapshot.state == "CONTAINMENT" and snapshot.peak_risk >= 70
    [update] = env["update"].call_args_list
    assert update.args == ("CA1",) and "ConversationRelay" in update.kwargs["twiml"]  # senior's <Dial> replaced
    env["caregiver"].assert_not_called()  # the caregiver pressed it; no self-alert
    assert client.post("/api/calls/CA1/contain", json=token).status_code == 409  # single use


def test_contain_refuses_unbridged_calls_other_actions_tokens_and_no_auth(dashboard, env):
    client, machine = dashboard
    client.portal.call(machine.start, "CA1")
    assert client.post("/api/calls/CA1/contain", json=credential(client, "contain")).status_code == 409
    assert client.portal.call(machine.snapshot, "CA1").state == "SCREENING"
    client.portal.call(transferred, machine, "CA2", 10)
    hangup = credential(client, "hangup", "CA2")
    assert client.post("/api/calls/CA2/contain", json=hangup).status_code == 409  # bound to its action
    assert client.post("/api/calls/CA2/contain", json=credential(client, "contain", "CA1")).status_code == 409
    assert client.post("/api/calls/CA2/contain", json={"token": "x"}, headers={"Authorization": ""}).status_code == 401
    assert client.portal.call(machine.snapshot, "CA2").state == "APPROVED_TRANSFER"


def test_senior_keypad_nine_still_alerts_the_caregiver(env):
    machine = CallStateMachine(FakeRedis())

    async def scenario():
        await transferred(machine, "CA1", 10)
        assert await hooks.senior_digit(machine, "CA1", "9")

    asyncio.run(scenario())
    assert env["caregiver"].call_args.args[0].startswith("Urgent: the senior pressed 9")
