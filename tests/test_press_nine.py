"""Phase 4 press-9: the senior's 9 on a bridged call hands the caller to containment (deterministic)."""

import asyncio

import pytest
from fakeredis.aioredis import FakeRedis

from backend.app import twilio_webhooks
from backend.app.state_machine import CallState, CallStateMachine

SID = "CA" + "9" * 32


@pytest.fixture
def twilio(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("CAREGIVER_PHONE_NUMBER", "+15550002222")
    sent = {"update": [], "sms": []}
    monkeypatch.setattr(twilio_webhooks, "update_call", lambda sid, **kw: sent["update"].append((sid, kw)))
    monkeypatch.setattr(twilio_webhooks, "send_sms", lambda body: sent["sms"].append(body))
    return sent


async def bridged():
    m = CallStateMachine(FakeRedis())
    await m.start(SID)
    await m.apply_risk(SID, await m.begin_turn(SID), 10)
    assert await m.approve_transfer(SID, await m.issue_approval(SID), authenticated=True)
    return m


def test_nine_on_bridged_call_contains_caller_drops_senior_and_alerts(twilio):
    async def scenario():
        m = await bridged()
        assert await twilio_webhooks.senior_digit(m, SID, "9")
        s = await m.snapshot(SID)
        assert (s.state, s.peak_risk) == (CallState.CONTAINMENT, 70)
        with pytest.raises(ValueError):
            await m.issue_approval(SID)  # containment is permanent: no second transfer
        assert not await twilio_webhooks.senior_digit(m, SID, "9")  # repeated 9 does nothing

    asyncio.run(scenario())
    [(sid, kw)] = twilio["update"]
    assert sid == SID and "<ConversationRelay" in kw["twiml"] and "wss://demo.test/ws/relay" in kw["twiml"]
    [body] = twilio["sms"]
    assert body.startswith("Urgent: the senior pressed 9") and "HANGUP" in body


def test_relay_exit_after_transfer_keeps_call_escalatable(twilio):
    async def scenario():
        m = CallStateMachine(FakeRedis())
        await m.attach(SID, "relay-1")
        await m.apply_risk(SID, await m.begin_turn(SID), 10)
        assert await m.approve_transfer(SID, await m.issue_approval(SID), authenticated=True)
        left = await m.close_message(SID, relay_id="relay-1")  # Twilio swapped in the <Dial>
        assert (left.state, left.relay_id) == (CallState.APPROVED_TRANSFER, None)
        assert await twilio_webhooks.senior_digit(m, SID, "9")
        assert (await m.attach(SID, "relay-2")).state == CallState.CONTAINMENT  # caller rejoins the relay
        assert (await m.close_message(SID, external=True)).state == CallState.MESSAGE_CLOSED

    asyncio.run(scenario())


@pytest.mark.parametrize("digits", ["", "8", "19", "99", "9#", "*9", None])
def test_other_digits_are_ignored(twilio, digits):
    async def scenario():
        m = await bridged()
        assert not await twilio_webhooks.senior_digit(m, SID, digits)
        return (await m.snapshot(SID)).state

    assert asyncio.run(scenario()) == CallState.APPROVED_TRANSFER
    assert twilio == {"update": [], "sms": []}


def test_accidental_nine_before_bridge_is_ignored(twilio):
    async def scenario():
        m = CallStateMachine(FakeRedis())
        await m.start(SID)
        assert not await twilio_webhooks.senior_digit(m, SID, "9")
        assert not await twilio_webhooks.senior_digit(m, "CA" + "0" * 32, "9")  # unknown call
        return (await m.snapshot(SID)).state

    assert asyncio.run(scenario()) == CallState.SCREENING
    assert twilio == {"update": [], "sms": []}


def test_rebridge_failure_keeps_containment_and_still_alerts(twilio, monkeypatch):
    def down(sid, **kw):
        raise RuntimeError("twilio down")

    monkeypatch.setattr(twilio_webhooks, "update_call", down)

    async def scenario():
        m = await bridged()
        assert await twilio_webhooks.senior_digit(m, SID, "9")
        return (await m.snapshot(SID)).state

    assert asyncio.run(scenario()) == CallState.CONTAINMENT
    assert len(twilio["sms"]) == 1
    assert "may still be connected" in twilio["sms"][0]
