import asyncio
import re
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from backend.app import twilio_webhooks as hooks
from backend.app.classifier import Category, Signal
from backend.app.main import app
from backend.app.state_machine import CallStateMachine


@pytest.fixture
def family(monkeypatch):
    for key, value in {
        "PUBLIC_BASE_URL": "https://example.test",
        "TWILIO_AUTH_TOKEN": "secret",
        "TWILIO_PHONE_NUMBER": "+14155550001",
        "CAREGIVER_PHONE_NUMBER": "+14155550002",
        "SENIOR_PHONE_NUMBER": "+14155550003",
    }.items():
        monkeypatch.setenv(key, value)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    send, update = Mock(), Mock()
    monkeypatch.setattr(hooks, "send_sms", send)
    monkeypatch.setattr(hooks, "update_call", update)
    with TestClient(app) as client:

        def sms(body, sender="+14155550002", signed=True):
            fields = {"From": sender, "To": "+14155550001", "Body": body}
            signature = RequestValidator("secret").compute_signature("https://example.test/twilio/sms", fields)
            return client.post("/twilio/sms", data=fields, headers={"X-Twilio-Signature": signature if signed else ""})

        async def notify(sid, risk):
            await machine.start(sid)
            turn = await machine.begin_turn(sid)
            snapshot = await machine.apply_risk(sid, turn, risk)
            signals = [Signal(category=Category.CREDENTIALS, quote="PIN 123456", turn_id=turn)]
            await asyncio.gather(*(hooks.notify_risk(machine, sid, snapshot, signals) for _ in range(3)))

        yield sms, lambda sid, risk: client.portal.call(notify, sid, risk), send, update


def commands(body):
    code = re.search(r"HANGUP ([A-F0-9]+)", body)[1]
    token = re.search(r"APPROVE \w+ ([\w-]+)", body)
    return code, token and token[1]


def test_max_one_alert_per_band_and_closed_transfer_gate(family):
    sms, notify, send, update = family
    for risk in [25, 40, 60, 70, 99]:
        notify("CA1", risk)
    review, urgent = [c.args[0] for c in send.call_args_list]
    assert review.startswith("Review") and urgent.startswith("Urgent")
    assert "[redacted]" in review and "123456" not in review
    code, token = commands(review)
    assert commands(urgent)[1] is None
    assert sms(f"APPROVE {code} {token}").status_code == 200
    update.assert_not_called()


def test_authenticated_hangup_ignores_optouts_and_replay(family):
    sms, notify, send, update = family
    notify("CA1", 85)
    code, _ = commands(send.call_args.args[0])
    for word in ["STOP", "CANCEL", "END", "HANGUP extra"]:
        assert sms(f"{word} {code}").status_code == 200
    assert sms(f"HANGUP {code}", signed=False).status_code == 403
    assert sms(f"HANGUP {code}", sender="+14155550004").status_code == 403
    update.assert_not_called()
    for _ in range(2):
        assert sms(f"HANGUP {code}").status_code == 200
    update.assert_called_once_with("CA1", status="completed")


# E2E finding: the alert reads "Reply HANGUP <code>." and the copied period used to make the command a no-op.
def test_commands_copied_with_trailing_period_still_work(family):
    sms, notify, send, update = family
    notify("CA1", 85)
    code, _ = commands(send.call_args.args[0])
    assert sms(f"HANGUP {code}.").status_code == 200
    update.assert_called_once_with("CA1", status="completed")
    notify("CA2", 45)
    code, token = commands(send.call_args.args[0])
    sms(f"APPROVE {code} {token}.")
    assert update.call_args.args == ("CA2",) and "twiml" in update.call_args.kwargs


def test_approval_call_binding_single_use_and_fixed_destination(family):
    sms, notify, send, update = family
    notify("CA1", 40)
    notify("CA2", 45)
    first, second = [commands(c.args[0]) for c in send.call_args_list]
    sms(f"APPROVE {second[0]} {first[1]}")
    update.assert_not_called()
    for _ in range(2):
        sms(f"APPROVE {first[0]} {first[1]}")
    assert update.call_count == 1
    assert update.call_args.args == ("CA1",)
    assert ET.fromstring(update.call_args.kwargs["twiml"]).findtext("Dial") == "+14155550003"
