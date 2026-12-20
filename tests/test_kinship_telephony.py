"""ScamShield 2.0 (IDEA.md 7-8): telephony adjustments and the kinship handshake."""

import asyncio
import time
from xml.etree import ElementTree

import pytest
from fakeredis.aioredis import FakeRedis

from backend.app import twilio_webhooks, ws_relay
from backend.app.classifier import Category
from backend.app.state_machine import CallState, CallStateMachine
import test_adversarial
from test_adversarial import FAMILY, LINE, SID, classification, connect, prompt, setup, signed

system = test_adversarial.system  # reuse the signed-HTTP/WS fixture


def run(coro):
    return asyncio.run(coro)


def test_adjustments_add_clamp_and_revoke_approval():
    async def scenario():
        m = CallStateMachine(FakeRedis())
        await m.start("A")
        turn = await m.begin_turn("A")
        await m.apply_risk("A", turn, 0)
        token = await m.issue_approval("A")
        s = await m.adjust("A", {"stir": 15})
        assert (s.current_risk, s.state) == (15, CallState.SCREENING)  # increase revokes the pending approval
        assert not await m.approve_transfer("A", token, authenticated=True)
        s = await m.adjust("A", {"stir": 15, "voip": 10, "x": 100})
        assert s.current_risk == 100 and s.peak_risk == 100  # clamped, not 125
        with pytest.raises(ValueError):
            await m.adjust("A", {"stir": 101})
        with pytest.raises(ValueError):
            await m.adjust("A", {})

    run(scenario())


def test_telephony_signal_counts_with_classifier_evidence():
    async def scenario():
        m = CallStateMachine(FakeRedis())
        await m.start("A")
        await m.adjust("A", {"stir": 15})
        turn = await m.begin_turn("A")
        turns = {turn: "pay now with gift cards"}
        s = await m.apply_classification("A", classification(turn, (Category.PAYMENT, turn, "gift cards")), turns)
        assert s.current_risk == 45 and s.state == CallState.REVIEW  # 30 + 15

    run(scenario())


def kin_machine():
    m = CallStateMachine(FakeRedis())

    async def go():
        await m.start("A")
        await m.adjust("A", {"stir": 20})  # baseline 20 so a -40 is visible and clamps at 0
        await m.start_kinship("A", challenge_seconds=45)
        return m

    return m, go


def test_kinship_outcomes():
    async def scenario():
        m, go = kin_machine()
        await go()
        assert not await m.start_kinship("A", challenge_seconds=45)  # one check per call
        s = await m.record_kinship("A", reply="YES")
        assert s.current_risk == 20  # YES alone lowers nothing
        s = await m.record_kinship("A", challenge="pass")
        assert s.current_risk == 0 and s.peak_risk == 20  # -40 clamped, peak kept
        s = await m.record_kinship("A", reply="IMPOSTOR")
        assert s.kin_reply == "YES" and s.current_risk == 0  # first reply wins

    run(scenario())


def test_impostor_and_failed_challenge_raise_risk_and_never_unblock_containment():
    async def scenario():
        m, go = kin_machine()
        await go()
        s = await m.record_kinship("A", reply="IMPOSTOR")
        assert s.current_risk == 70 and s.state == CallState.CONTAINMENT
        s = await m.record_kinship("A", challenge="pass")
        assert s.state == CallState.CONTAINMENT  # peak >= 70 is permanent
        assert (await m.record_kinship("A", challenge="pass")).peak_risk == 70

    run(scenario())


def test_no_kinship_reply_is_unverified_not_impostor():
    async def scenario():
        m, go = kin_machine()
        await go()
        s = await m.snapshot("A")
        assert s.kin_reply is None and s.current_risk == 20
        # Keypad challenge unanswered past its deadline fails (+25); the SMS alone never adds IMPOSTOR weight.
        assert await m.expire_kinship("A") is None
        await m._update("A", lambda s, *_: setattr(s, "kin_deadline", time.time() - 1))
        s = await m.expire_kinship("A")
        assert (s.kin_challenge, s.current_risk) == ("fail", 45)

    run(scenario())


def test_safeword_is_hashed_and_limited_to_two_tries():
    async def scenario():
        m, go = kin_machine()
        await go()
        with pytest.raises(ValueError):
            await m.set_safeword("123")
        await m.set_safeword("246810")
        raw = repr(await m.redis.hgetall("scamshield:safeword"))
        assert "246810" not in raw
        assert not await m.check_safeword("000000") and await m.check_safeword("246810")
        tries = await m.reserve_safeword_try("A")
        s = await m.record_safeword_attempt("A", False, tries)
        assert s.kin_challenge is None
        tries = await m.reserve_safeword_try("A")
        assert await m.reserve_safeword_try("A") is None  # a rapid third '#' is refused before any hashing
        s = await m.record_safeword_attempt("A", False, tries)
        assert s.kin_challenge == "fail"
        assert await m.reserve_safeword_try("A") is None

    run(scenario())


# Review finding: a late IMPOSTOR SMS or keypad deadline used to rewrite APPROVED_TRANSFER to REVIEW, so press 9
# could not fire, the relay teardown closed the bridged call, and a second approval could be issued.
def test_late_kinship_result_keeps_a_bridged_call_bridged():
    async def scenario():
        m, go = kin_machine()
        await go()
        turn = await m.begin_turn("A")
        await m.apply_risk("A", turn, 0)
        assert await m.approve_transfer("A", await m.issue_approval("A"), authenticated=True)
        s = await m.record_kinship("A", reply="IMPOSTOR")
        assert s.state == CallState.APPROVED_TRANSFER and s.peak_risk == 70  # risk recorded, state kept
        with pytest.raises(ValueError):
            await m.issue_approval("A")
        await m._update("A", lambda s, *_: setattr(s, "kin_deadline", time.time() - 1))
        await m.expire_kinship("A")
        assert (await m.escalate("A")).state == CallState.CONTAINMENT  # press 9 still works

    run(scenario())


def test_voice_twiml_forwards_validated_stir_parameter(system):
    def post(fields):
        return system.client.post(
            "/twilio/voice", data=fields, headers=signed("https://demo.test/twilio/voice", fields)
        )

    root = ElementTree.fromstring(post({"StirVerstat": "TN-Validation-Failed-A"}).content)
    assert root.find("Connect/ConversationRelay/Parameter").attrib == {
        "name": "stir",
        "value": "TN-Validation-Failed-A",
    }
    root = ElementTree.fromstring(post({"StirVerstat": "<x/>"}).content)
    assert root.find("Connect/ConversationRelay/Parameter") is None


def test_relay_applies_stir_from_setup(system):
    with connect(system.client) as ws:
        ws.send_json({"type": "setup", "callSid": SID, "customParameters": {"stir": "No-TN-Validation"}})
        assert ws.receive_json()["token"] == ws_relay.GREETING
        for _ in range(50):
            if system.client.portal.call(system.machine.snapshot, SID).current_risk == 15:
                break
            time.sleep(0.05)
        assert system.client.portal.call(system.machine.snapshot, SID).current_risk == 15
    system.update.assert_not_called()  # telephony signals never end or block a call


def test_sms_impostor_reply_is_call_bound_and_single_use(system):
    machine, client = system.machine, system.client

    def sms(body):
        fields = {"From": FAMILY, "To": LINE, "Body": body}
        return client.post("/twilio/sms", data=fields, headers=signed("https://demo.test/twilio/sms", fields))

    async def prepare():
        await machine.start(SID)
        await machine.start_kinship(SID, challenge_seconds=None)
        return await twilio_webhooks.issue_code(machine, SID)

    code = client.portal.call(prepare)
    assert sms(f"IMPOSTOR {'0' * 10}").status_code == 200  # unknown code: ignored
    assert client.portal.call(machine.snapshot, SID).kin_reply is None
    assert sms(f"IMPOSTOR {code}.").status_code == 200
    s = client.portal.call(machine.snapshot, SID)
    assert (s.kin_reply, s.current_risk) == ("IMPOSTOR", 50)
    assert sms(f"YES {code}").status_code == 200  # replay: code already consumed
    assert client.portal.call(machine.snapshot, SID).kin_reply == "IMPOSTOR"


def test_relay_dtmf_safeword_pass_and_digits_stay_out_of_state(system, monkeypatch):
    machine, client = system.machine, system.client
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)

    async def family_claim(turn, turns):
        return classification(turn, (Category.FAMILY, turn, "my grandson"))

    async def reply(history, **_):
        yield "Okay."

    monkeypatch.setattr(ws_relay, "classify_turn", family_claim)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    client.portal.call(machine.set_safeword, "246810")
    with connect(client) as ws:
        setup(ws, SID)
        prompt(ws, "This is my grandson in trouble")
        while ws.receive_json()["last"] is not True:
            pass
        for _ in range(100):  # kinship SMS goes out, then the next turn asks for the safe word
            if client.portal.call(machine.snapshot, SID).kin_started and system.send.called:
                break
            time.sleep(0.02)
        assert "IMPOSTOR" in system.send.call_args_list[-1].args[0]
        prompt(ws, "Hello?")
        tokens = []
        while True:
            m = ws.receive_json()
            tokens.append(m["token"])
            if m["last"]:
                break
        assert ws_relay.SAFEWORD in tokens
        for digit in "246810#":
            ws.send_json({"type": "dtmf", "digit": digit})
        for _ in range(100):
            if client.portal.call(machine.snapshot, SID).kin_challenge:
                break
            time.sleep(0.02)
        s = client.portal.call(machine.snapshot, SID)
        assert s.kin_challenge == "pass"
        assert "246810" not in repr(s)
