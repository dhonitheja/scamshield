"""NFR-003.6/.7 (ADR-014, PLAN-004): Twilio REST failures never 500, terminal ops retry fail-closed,
transfer is never retried, a failed alert send releases its claim, and logs carry class names only."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from requests.exceptions import ReadTimeout
from twilio.base.exceptions import TwilioRestException
from twilio.request_validator import RequestValidator

from backend.app import twilio_webhooks as hooks
from backend.app import ws_relay
from backend.app.classifier import Category, Signal
from backend.app.main import app
from backend.app.events import STREAM
from backend.app.state_machine import CallState, CallStateMachine
from test_disconnect import contained, fake_ws
from test_twilio_webhooks import commands

AUTH = "tok-auth"  # deliberately not "secret": the PII test greps for that word
CAREGIVER, LINE, SENIOR = "+14155550002", "+14155550001", "+14155550003"
REAL_UPDATE_CALL = hooks.update_call
URI = "https://api.twilio.com/x"


def timeout():
    return ReadTimeout()


def rest_error():
    # The message carries PII on purpose so the log assertions have something to catch.
    return TwilioRestException(500, URI, "+14155550002 CA1 boom")


EXCS = pytest.mark.parametrize("make_exc", [timeout, rest_error], ids=["ReadTimeout", "TwilioRestException"])


@pytest.fixture
def family(monkeypatch):
    for key, value in {
        "PUBLIC_BASE_URL": "https://example.test",
        "TWILIO_AUTH_TOKEN": AUTH,
        "TWILIO_ACCOUNT_SID": "ACtest",
        "TWILIO_PHONE_NUMBER": LINE,
        "CAREGIVER_PHONE_NUMBER": CAREGIVER,
        "SENIOR_PHONE_NUMBER": SENIOR,
        "DASHBOARD_TOKEN": "family",
    }.items():
        monkeypatch.setenv(key, value)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    send, update = Mock(), Mock()
    monkeypatch.setattr(hooks, "send_sms", send)
    monkeypatch.setattr(hooks, "update_call", update)
    monkeypatch.setattr(ws_relay, "update_call", update)
    monkeypatch.setattr(hooks, "TWILIO_RETRY_BACKOFF_SECONDS", 0)
    with TestClient(app) as client:

        def sms(body):
            fields = {"From": CAREGIVER, "To": LINE, "Body": body}
            signature = RequestValidator(AUTH).compute_signature("https://example.test/twilio/sms", fields)
            return client.post("/twilio/sms", data=fields, headers={"X-Twilio-Signature": signature})

        async def notify(sid, risk):
            await machine.start(sid)  # idempotent
            turn = await machine.begin_turn(sid)
            snapshot = await machine.apply_risk(sid, turn, risk)
            signals = [Signal(category=Category.CREDENTIALS, quote="PIN 123456", turn_id=turn)]
            try:
                await hooks.notify_risk(machine, sid, snapshot, signals)
            except Exception as exc:
                return exc
            return None

        def api(path, json):
            return client.post(path, json=json, headers={"Authorization": "Bearer family"})

        yield SimpleNamespace(
            client=client,
            machine=machine,
            send=send,
            update=update,
            sms=sms,
            api=api,
            alert=lambda sid, risk: client.portal.call(notify, sid, risk),
            snapshot=lambda sid: client.portal.call(machine.snapshot, sid),
            approve=lambda sid, token: client.portal.call(
                lambda: machine.approve_transfer(sid, token, authenticated=True)
            ),
            run=client.portal.call,
        )


def empty_twiml(response):
    return response.status_code == 200 and response.text == "<Response/>"


# NFR-003.6 (SDK timeout): the REST client carries a hard 4 s HTTP timeout; no network (Client is lazy).
# The SDK INFO logger (URLs carry Account/Call SIDs) is pinned at WARNING or above.
def test_client_carries_sdk_timeout(monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACtest")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH)
    assert hooks.TWILIO_TIMEOUT_SECONDS == 4
    assert hooks.client().http_client.timeout == 4
    assert logging.getLogger("twilio.http_client").getEffectiveLevel() >= logging.WARNING


# NFR-003.6 (retry policy): attempts bound the calls; exhaustion raises one typed error that does not chain the
# PII-bearing original; a retry that succeeds returns its value.
@EXCS
def test_twilio_call_attempts_and_typed_error(monkeypatch, make_exc):
    monkeypatch.setattr(hooks, "TWILIO_RETRY_BACKOFF_SECONDS", 0)
    error = hooks.TwilioCallError
    assert not issubclass(error, (KeyError, ValueError, RuntimeError))  # would be remapped to 404/409/500

    for attempts in (2, 1):
        fn = Mock(side_effect=make_exc())
        with pytest.raises(error) as caught:
            asyncio.run(hooks.twilio_call(fn, "CA1", attempts=attempts, status="completed"))
        assert fn.call_count == attempts
        assert caught.value.__cause__ is None and caught.value.__context__ is None
        fn.assert_called_with("CA1", status="completed")

    fn = Mock(side_effect=[make_exc(), "ok"])
    assert asyncio.run(hooks.twilio_call(fn, attempts=2)) == "ok"
    assert fn.call_count == 2


# NFR-003.6, FR-010.3 AC-1, FR-009.4 AC-1, FR-009.6 AC-1: SMS HANGUP retries the terminal update once, returns the
# uniform empty TwiML (not 500), the state is closed anyway, and the code stays consumed.
@EXCS
def test_sms_hangup_retries_then_closes(family, make_exc):
    assert family.alert("CA1", 85) is None
    code, _ = commands(family.send.call_args.args[0])
    family.update.side_effect = make_exc()
    assert empty_twiml(family.sms(f"HANGUP {code}"))
    assert family.update.call_count == 2
    assert all(c.args == ("CA1",) and c.kwargs == {"status": "completed"} for c in family.update.call_args_list)
    assert family.snapshot("CA1").state == CallState.MESSAGE_CLOSED
    assert empty_twiml(family.sms(f"HANGUP {code}"))
    assert family.update.call_count == 2


# NFR-003.6, ADR-014 (transfer never retried), FR-009.6 AC-1: a failed SMS APPROVE returns empty TwiML after one
# attempt; the token is consumed and the call returns to its risk state (REVIEW at 45).
@EXCS
def test_sms_approve_failure_empty_twiml_token_consumed(family, make_exc):
    assert family.alert("CA1", 45) is None
    code, token = commands(family.send.call_args.args[0])
    assert token
    family.update.side_effect = make_exc()
    assert empty_twiml(family.sms(f"APPROVE {code} {token}"))
    assert family.update.call_count == 1
    assert family.snapshot("CA1").state == CallState.REVIEW  # screening resumes; caller turns are not blocked
    assert family.approve("CA1", token) is False


# NFR-003.6, ADR-014, FR-010.5 AC-1: dashboard transfer failure is 502 (not 500/404) after one attempt; the token is
# consumed, so a replay gets 409.
@EXCS
def test_dashboard_transfer_failure_502_token_consumed(family, make_exc):
    family.alert("CA1", 45)
    _, token = commands(family.send.call_args.args[0])
    family.update.side_effect = make_exc()
    assert family.api("/api/calls/CA1/transfer", {"token": token}).status_code == 502
    assert family.update.call_count == 1
    assert family.api("/api/calls/CA1/transfer", {"token": token}).status_code == 409
    assert family.update.call_count == 1


# FR-010.5 AC-1: a missing TWILIO_ACCOUNT_SID (KeyError inside the real update_call) is a Twilio failure (502),
# not "Unknown call" (404). The client is never built, so there is no network.
def test_missing_account_sid_is_502_not_404(family, monkeypatch):
    family.alert("CA1", 45)
    _, token = commands(family.send.call_args.args[0])
    monkeypatch.setattr(hooks, "update_call", REAL_UPDATE_CALL)
    monkeypatch.delenv("TWILIO_ACCOUNT_SID")
    assert family.api("/api/calls/CA1/transfer", {"token": token}).status_code == 502


# NFR-003.6, FR-010.3 AC-1 (orchestrator default 1): dashboard hangup failure is 502 after 2 attempts; the state is
# closed and the credential consumed (replay 409).
def test_dashboard_hangup_failure_502_state_closed(family):
    family.run(family.machine.start, "CA1")
    token = family.api("/api/calls/CA1/token", {"action": "hangup"}).json()["token"]
    family.update.side_effect = TwilioRestException(500, URI, "+14155550002 CA1 boom")
    assert family.api("/api/calls/CA1/hangup", {"token": token}).status_code == 502
    assert family.update.call_count == 2
    assert family.snapshot("CA1").state == CallState.MESSAGE_CLOSED
    assert family.api("/api/calls/CA1/hangup", {"token": token}).status_code == 409
    assert family.update.call_count == 2


# FR-009.1 AC-1/AC-2, NFR-001 (fail closed): an unset or invalid channel setting is 403 (not 500), checked before any
# Redis access, so a valid code is not consumed and no call is touched.
@pytest.mark.parametrize(
    "setting,value",
    [("CAREGIVER_PHONE_NUMBER", None), ("TWILIO_PHONE_NUMBER", None), ("CAREGIVER_PHONE_NUMBER", "not-a-number")],
    ids=["no_caregiver", "no_line", "invalid_caregiver"],
)
def test_sms_unconfigured_channel_403(family, monkeypatch, setting, value):
    key = hooks.code_key("ABCDEF0123")
    family.run(family.machine.redis.set, key, "CA1")
    if value is None:
        monkeypatch.delenv(setting)
    else:
        monkeypatch.setenv(setting, value)
    assert family.sms("HANGUP ABCDEF0123").status_code == 403
    assert family.run(family.machine.redis.exists, key) == 1
    family.update.assert_not_called()


# FR-010.1 AC-2, FR-009.6 AC-1: missing SENIOR_PHONE_NUMBER on SMS APPROVE is empty TwiML and consumes nothing.
def test_sms_missing_senior_number_empty_twiml_nothing_consumed(family, monkeypatch):
    family.alert("CA1", 45)
    code, token = commands(family.send.call_args.args[0])
    monkeypatch.delenv("SENIOR_PHONE_NUMBER")
    assert empty_twiml(family.sms(f"APPROVE {code} {token}"))
    family.update.assert_not_called()
    assert family.snapshot("CA1").state == CallState.AWAITING_APPROVAL
    assert family.approve("CA1", token) is True


# NFR-003.7, FR-008.2 AC-1: a failed send releases the band claim, the next turn re-sends, and once a send succeeds
# no duplicate follows. For Review, the re-issued token supersedes the undelivered one.
@pytest.mark.parametrize(
    "risk,flag", [(45, "review_alert_claimed"), (85, "urgent_alert_claimed")], ids=["Review", "Urgent"]
)
@EXCS
def test_alert_send_failure_releases_claim_then_resends_once(family, make_exc, risk, flag):
    family.send.side_effect = [make_exc(), None, None]
    assert isinstance(family.alert("CA1", risk), hooks.TwilioCallError)
    assert getattr(family.snapshot("CA1"), flag) is False
    assert family.alert("CA1", risk) is None
    assert family.send.call_count == 2
    assert getattr(family.snapshot("CA1"), flag) is True
    assert family.alert("CA1", risk) is None
    assert family.send.call_count == 2
    if risk == 45:
        _, first = commands(family.send.call_args_list[0].args[0])
        _, second = commands(family.send.call_args_list[1].args[0])
        assert first and second and first != second
        assert family.approve("CA1", first) is False
        assert family.approve("CA1", second) is True


# NFR-003.7: "pre-delivery" includes non-Twilio errors inside the send (config RuntimeError from phone()).
def test_alert_config_error_releases_claim(family):
    family.send.side_effect = RuntimeError("Configure TWILIO_PHONE_NUMBER with an E.164 number")
    assert family.alert("CA1", 85) is not None
    assert family.snapshot("CA1").urgent_alert_claimed is False


# FR-008.7 AC-1, NFR-002: deliver_alert swallows the failure and logs class names only (no number, SID, message,
# traceback, command code or SMS body).
def test_deliver_alert_logs_class_only(family, caplog):
    family.send.side_effect = TwilioRestException(500, URI, "+14155550002 CA1 boom")

    async def scenario():
        machine = family.machine
        await machine.start("CA1")
        turn = await machine.begin_turn("CA1")
        snapshot = await machine.apply_risk("CA1", turn, 85)
        signals = [Signal(category=Category.CREDENTIALS, quote="PIN 123456", turn_id=turn)]
        await ws_relay.deliver_alert(machine, "CA1", snapshot, signals)

    with caplog.at_level(logging.ERROR):
        family.run(scenario)
    code, _ = commands(family.send.call_args.args[0])
    for expected in ("alert_failed", "TwilioCallError", "twilio_error", "TwilioRestException"):
        assert expected in caplog.text
    for secret in ("+14155550002", "CA1", "boom", "Traceback", code, "risk"):
        assert secret not in caplog.text


# FR-015.3 AC-1, NFR-003.6: end_call's terminal update goes through the wrapper with 2 attempts. (a) a transient
# failure then success logs nothing; (b) persistent failure logs end_call_failed. State and socket close either way.
@pytest.mark.parametrize(
    "effects,failed",
    [([ReadTimeout(), None], False), ([ReadTimeout(), ReadTimeout()], True)],
    ids=["retry_succeeds", "always_fails"],
)
def test_end_call_through_wrapper(monkeypatch, caplog, effects, failed):
    monkeypatch.setattr(hooks, "TWILIO_RETRY_BACKOFF_SECONDS", 0)
    update = Mock(side_effect=effects)
    monkeypatch.setattr(ws_relay, "update_call", update)
    ws = fake_ws()

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await contained(machine, "r")
        assert await ws_relay.end_call(ws, machine, "sid", "r", set(), None, reason="disconnect") is True
        return await machine.snapshot("sid")

    with caplog.at_level(logging.ERROR):
        snapshot = asyncio.run(scenario())
    assert update.call_count == 2
    update.assert_called_with("sid", status="completed")
    assert ("end_call_failed" in caplog.text) is failed
    assert snapshot.state == CallState.MESSAGE_CLOSED
    ws.send_json.assert_awaited_once_with({"type": "end"})
    ws.close.assert_awaited_once()


# NFR-002 / ADR-017: across failed HANGUP, APPROVE and alert sends, logs carry event, class and HTTP status only;
# never numbers, SIDs, the exception message, a traceback, the HANGUP code or the APPROVE token.
def test_failure_logs_carry_no_pii(family, caplog):
    def pii():
        return TwilioRestException(404, URI, "+14155550002 +14155550003 CA1 secret")

    with caplog.at_level(logging.ERROR):
        family.send.side_effect = [pii(), None, None]
        assert family.alert("CA1", 85) is not None  # failed send (case 9)
        assert family.alert("CA1", 85) is None
        hangup_code, _ = commands(family.send.call_args.args[0])
        family.update.side_effect = pii()
        assert empty_twiml(family.sms(f"HANGUP {hangup_code}"))  # case 3
        assert family.alert("CA2", 45) is None
        approve_code, token = commands(family.send.call_args.args[0])
        assert empty_twiml(family.sms(f"APPROVE {approve_code} {token}"))  # case 4
    assert family.update.call_count == 3
    assert "event=twilio_error" in caplog.text and "http_status=404" in caplog.text
    for secret in ("+1415555000", "CA1", "CA2", "secret", "Traceback", hangup_code, approve_code, token):
        assert secret not in caplog.text


# Transfer failure recovery: a failed dashboard transfer returns the call to its risk state, publishes each state
# change to the dashboard stream, and a freshly issued credential can retry the transfer.
def test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds(family):
    family.alert("CA1", 45)
    token = family.api("/api/calls/CA1/token", {"action": "transfer"}).json()["token"]
    family.update.side_effect = rest_error()
    assert family.api("/api/calls/CA1/transfer", {"token": token}).status_code == 502
    assert family.snapshot("CA1").state == CallState.REVIEW
    family.update.side_effect = None
    retry = family.api("/api/calls/CA1/token", {"action": "transfer"}).json()["token"]
    assert family.api("/api/calls/CA1/transfer", {"token": retry}).status_code == 204
    assert family.update.call_count == 2
    assert family.snapshot("CA1").state == CallState.APPROVED_TRANSFER
    entries = family.run(family.machine.redis.xrange, STREAM)
    states = [json.loads(fields[b"event"])["state"] for _, fields in entries]
    assert states == ["AWAITING_APPROVAL", "REVIEW", "AWAITING_APPROVAL", "APPROVED_TRANSFER"]
