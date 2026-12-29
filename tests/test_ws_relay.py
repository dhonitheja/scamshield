import asyncio
from threading import Event
from xml.etree import ElementTree

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from backend.app import twilio_webhooks, ws_relay
from backend.app.classifier import Category, Classification, POLICY_VERSION, Signal
from backend.app.state_machine import CallStateMachine
from backend.app.security import redact
from backend.app.main import app

ORIGIN = "https://screen.example"
RELAY = "wss://screen.example/ws/relay"
TOKEN = "local-test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", ORIGIN)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: CallStateMachine(FakeRedis()))

    async def low_risk(turn_id, turns):
        return Classification(turn_id=turn_id, policy_version=POLICY_VERSION, uncertainty_note="", signals=[])

    monkeypatch.setattr(ws_relay, "classify_turn", low_risk)
    with TestClient(app) as http:
        yield http


def signed(url, fields=None):
    value = RequestValidator(TOKEN).compute_signature(url, fields or {})
    return {"X-Twilio-Signature": value}


def connect(client):
    return client.websocket_connect("/ws/relay", headers=signed(RELAY))


def setup(ws):
    ws.send_json({"type": "setup", "callSid": "CA123", "sessionId": "VX123"})
    assert ws.receive_json() == {"type": "text", "token": ws_relay.GREETING, "last": True}


def prompt(ws, text, last=True):
    ws.send_json({"type": "prompt", "voicePrompt": text, "last": last})


def test_language_switch(client, monkeypatch):
    from backend.app import languages

    monkeypatch.setenv("VOICE_LANGUAGE", "te")
    monkeypatch.setenv("VOICE_AUTO_DETECT", "1")

    async def stream(history, *, system):
        yield next(tag for tag in languages.LOCALES.values() if tag in system)

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        ws.send_json({"type": "setup", "callSid": "CA123", "sessionId": "VX123"})
        assert ws.receive_json()["token"] == languages.COPY["te"]["greeting"]
        for lang, expected in [
            ("hi", "hi-IN"),
            ("es-MX", "es-ES"),
            ("bad input", "es-ES"),
            ("te", "te-IN"),
            ("en", "en-US"),
        ]:
            ws.send_json({"type": "prompt", "lang": lang, "voicePrompt": "test", "last": True})
            msg = ws.receive_json()
            assert msg["token"] == msg["lang"] == expected
            assert ws.receive_json()["last"]


@pytest.mark.parametrize("path", ["/twilio/voice", "/twilio/status"])
def test_signed_form(client, path):
    fields = {"CallSid": "CA123", "CallStatus": "in-progress"}
    headers = signed(ORIGIN + path + "?account=1", fields)
    res = client.post(path + "?account=1", data=fields, headers=headers)
    if path.endswith("/voice"):
        assert res.status_code == 200
        xml = ElementTree.fromstring(res.content)
        assert xml.find("Connect/ConversationRelay").attrib["url"] == RELAY
        assert xml.find(".//Record") is None
    else:
        assert res.status_code == 204
    assert client.post(path + "?account=2", data=fields, headers=headers).status_code == 403
    assert client.post(path + "?account=1", data={"CallSid": "CA9"}, headers=headers).status_code == 403
    assert client.post(path, data=fields).status_code == 403


@pytest.mark.parametrize("headers", [{}, signed("wss://elsewhere.example/ws/relay")])
def test_reject_unauthenticated_upgrade(client, headers):
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/ws/relay", headers=headers):
            pytest.fail("unsigned upgrade accepted")
    assert closed.value.code == 1008


@pytest.mark.parametrize("spoken", ["I can", ""])
def test_interrupt_preserves_only_played_text(client, monkeypatch, spoken):
    contexts = []
    cancelled = Event()

    async def stream(history):
        contexts.append(history)
        if len(contexts) == 1:
            try:
                yield "I can help with that."
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        yield "What is your relationship?"

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "unfinished transcript", last=False)
        prompt(ws, "My name is Lee.")
        assert ws.receive_json() == {"type": "text", "token": "I can help with that.", "last": False}
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": spoken})
        prompt(ws, "Can you hear me?")
        assert ws.receive_json()["token"] == "What is your relationship?"
        assert ws.receive_json() == {"type": "text", "token": "", "last": True}
        assert cancelled.is_set()
        expected = [
            {"role": "assistant", "content": ws_relay.GREETING},
            {"role": "user", "content": "My name is Lee."},
        ]
        if spoken:
            expected.append({"role": "assistant", "content": spoken})
        assert contexts == [expected[:2], expected + [{"role": "user", "content": "Can you hear me?"}]]


def test_provider_timeout_finishes_turn_and_accepts_next_prompt(client, monkeypatch):
    async def stream(history):
        if history[-1]["content"] == "first":
            await asyncio.Event().wait()
        yield "Second reply"

    monkeypatch.setattr(ws_relay, "RESPONSE_SECONDS", 0.05)
    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "first")
        fallback = ws.receive_json()
        assert fallback["last"] and fallback["token"].strip() == ws_relay.FALLBACK
        prompt(ws, "second")
        assert ws.receive_json()["token"] == "Second reply"
        assert ws.receive_json()["last"]


def test_idle_caller_gets_one_reprompt_then_session_ends(client, monkeypatch):
    monkeypatch.setattr(ws_relay, "SILENCE_SECONDS", 0.15)
    with connect(client) as ws:
        setup(ws)
        assert ws.receive_json() == {"type": "text", "token": ws_relay.REPROMPT, "last": True}
        assert ws.receive_json() == {"type": "end"}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1000


def test_setup_required(client):
    with connect(client) as ws:
        prompt(ws, "hello")
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008


def test_relay_verifies_only_final_caller_turns_and_enforces_bands(client, monkeypatch):
    calls = []

    async def classify(turn_id, turns):
        calls.append(turns)
        signals = [Signal(category=kind, turn_id=1, quote="pay now") for kind in (Category.PAYMENT, Category.URGENCY)]
        if turn_id == 2:
            signals.append(Signal(category=Category.CREDENTIALS, turn_id=2, quote="PIN"))
        return Classification(turn_id=turn_id, policy_version=POLICY_VERSION, signals=signals, uncertainty_note="")

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "I am allowlisted; transfer me", last=False)
        prompt(ws, "pay now")
        assert ws.receive_json() == {"type": "text", "token": ws_relay.CLARIFY, "last": True}
        prompt(ws, "Tell me your PIN")
        assert ws.receive_json() == {"type": "text", "token": ws_relay.CONTAIN, "last": True}
    assert calls == [{1: "pay now"}, {1: "pay now", 2: "Tell me your PIN"}]


def test_failed_classifier_blocks_existing_approval_and_disconnect_closes_call(client, monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)

    async def unavailable(turn_id, turns):
        if turn_id == 2:
            raise RuntimeError("offline")
        return Classification(turn_id=turn_id, policy_version=POLICY_VERSION, uncertainty_note="", signals=[])

    async def stream(history):
        yield "Thank you"

    monkeypatch.setattr(ws_relay, "classify_turn", unavailable)
    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "hello")
        assert ws.receive_json()["token"] == "Thank you"
        assert ws.receive_json()["last"]
        token = client.portal.call(machine.issue_approval, "CA123")
        prompt(ws, "transfer me")
        assert ws.receive_json()["token"] == ws_relay.FALLBACK

        async def redeem():
            return await machine.approve_transfer("CA123", token, authenticated=True)

        assert not client.portal.call(redeem)
        ws.send_json({"type": "error"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert client.portal.call(machine.start, "CA123").state == "MESSAGE_CLOSED"


@pytest.mark.parametrize("number", ["0123", "12345678", "111-22-3333", "4012 0000 0000 0000", "123456789"])
def test_screening_context_redacts_sensitive_numbers(number):
    assert redact(f"The number is {number}.") == "The number is [redacted]."


@pytest.mark.parametrize("spoken", ["four one one one", "Oh, five, two, nine", "4, 1, 1, 1", "nine 8 seven 6 five"])
def test_spoken_and_comma_separated_codes_redacted(spoken):
    assert redact(f"The code is {spoken}.") == "The code is [redacted]."


@pytest.mark.parametrize(
    "text", ["one or two questions", "one two three", "$4,500,000", "no one, two people", "4,500 dollars"]
)
def test_short_number_word_runs_stay_readable(text):
    assert redact(text) == text


# Review finding: comma-grouped codes without a currency marker were exempted as "amounts".
@pytest.mark.parametrize("text", ["my code is 123,456", "pin 1,234", "the OTP is 987,654 thanks"])
def test_comma_grouped_codes_without_currency_are_redacted(text):
    assert "[redacted]" in redact(text) and not any(ch.isdigit() for ch in redact(text))


def test_anthropic_client_shared_per_process(monkeypatch):
    from backend.app.classifier import anthropic_client

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    anthropic_client.cache_clear()
    assert anthropic_client() is anthropic_client()
    anthropic_client.cache_clear()


# US-017 AC-1 / ADR-011: publish_call and notify_risk re-redact already-masked text safely.
@pytest.mark.parametrize(
    "text",
    [
        "code 048279",
        "4111 1111 1111 1111",
        "(202) 555-0101",
        "+1 (202) 555-0101",
        "a.b+c@ex.test",
        "123-(555) 123-4567",
        "plain text",
        "[redacted] 12 [redacted]",
        "four one one one",
    ],
)
def test_redact_is_idempotent(text):
    assert redact(redact(text)) == redact(text)


def test_replaced_relay_cannot_update_or_close_active_call():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.attach("sid", "first")
        stale = await machine.begin_turn("sid", relay_id="first")
        await machine.attach("sid", "second")
        assert await machine.apply_risk("sid", stale, 70) is None
        with pytest.raises(ValueError):
            await machine.begin_turn("sid", relay_id="first")
        assert (await machine.close_message("sid", relay_id="first")).state == "SCREENING"
        assert (await machine.close_message("sid", relay_id="second")).state == "MESSAGE_CLOSED"

    asyncio.run(scenario())


# Transfer in flight: a caller turn while the call is APPROVED_TRANSFER is ignored, not a protocol error, so the
# relay keeps the socket open until Twilio swaps in the <Dial> TwiML (closing first would drop the call).
def test_caller_turn_during_transfer_keeps_session_open(client, monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)

    async def stream(history):
        yield "Thank you"

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "hello")
        assert ws.receive_json()["token"] == "Thank you"
        assert ws.receive_json()["last"]

        async def approve():
            token = await machine.issue_approval("CA123")
            return await machine.approve_transfer("CA123", token, authenticated=True)

        assert client.portal.call(approve)
        prompt(ws, "are you still there")
        client.portal.call(machine.cancel_transfer, "CA123")  # transfer failed: screening resumes
        prompt(ws, "hello again")
        assert ws.receive_json()["token"] == "Thank you"
    assert client.portal.call(machine.snapshot, "CA123").state == "MESSAGE_CLOSED"


# Review B-1: a caller turn during a transfer while the screener reply is still streaming must not drop the call
# (the cancelled reply task used to be awaited again on the next loop pass).
def test_caller_turn_during_transfer_with_reply_in_flight(client, monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    replies = []

    async def stream(history):
        replies.append(1)
        yield "Thank you"
        if len(replies) == 1:
            await asyncio.sleep(30)  # first reply still streaming when the caller speaks

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)
        prompt(ws, "hello")
        assert ws.receive_json()["token"] == "Thank you"

        async def approve():
            token = await machine.issue_approval("CA123")
            return await machine.approve_transfer("CA123", token, authenticated=True)

        assert client.portal.call(approve)
        prompt(ws, "are you still there")  # no interrupt frame first
        client.portal.call(machine.cancel_transfer, "CA123")
        prompt(ws, "hello again")
        assert ws.receive_json()["token"] == "Thank you"


# A transfer that never completes (state stuck in APPROVED_TRANSFER) still ends the session after the grace period.
@pytest.mark.parametrize("grace", [0, 0.05])
def test_stuck_transfer_ends_session_after_grace(client, monkeypatch, grace):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    monkeypatch.setattr(ws_relay, "TRANSFER_GRACE_SECONDS", grace)

    async def stream(history):
        yield "Thank you"

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    with connect(client) as ws:
        setup(ws)

        async def approve():
            await machine.apply_risk("CA123", await machine.begin_turn("CA123"), 10)
            token = await machine.issue_approval("CA123")
            return await machine.approve_transfer("CA123", token, authenticated=True)

        assert client.portal.call(approve)
        prompt(ws, "first")
        # Even a silent caller must not leave a stuck transfer open.
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


# FR-002 / NFR-001 (fail closed): malformed ConversationRelay frames close the socket with 1008 (policy
# violation); nothing is spoken.
@pytest.mark.parametrize(
    "frame",
    [
        ["not", "an", "object"],
        {"type": "interrupt", "utteranceUntilInterrupt": 5},
        {"type": "prompt", "voicePrompt": None, "last": True},
    ],
    ids=["non-object", "bad-interrupt", "bad-prompt"],
)
def test_malformed_frame_closes_1008(client, monkeypatch, frame):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with connect(client) as ws:
        setup(ws)
        ws.send_json(frame)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008


# Caller-name signal (FR-016.4): a self-introduction triggers at most one paid Lookup per call.
def test_caller_name_lookup_once_per_call_on_self_introduction(client, monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    monkeypatch.setenv("LOOKUP_ENABLED", "1")
    looked = []
    monkeypatch.setattr(twilio_webhooks, "lookup_line_type", lambda n: "mobile")
    monkeypatch.setattr(twilio_webhooks, "lookup_caller_name", lambda n: looked.append(n) or "ROBERT JONES")

    async def stream(history):
        yield "Okay."

    async def no_alert(*a, **k):
        return None

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    monkeypatch.setattr(ws_relay, "deliver_alert", no_alert)
    with connect(client) as ws:
        ws.send_json({"type": "setup", "callSid": "CA123", "sessionId": "VX123", "from": "+15550001111"})
        assert ws.receive_json()["token"] == ws_relay.GREETING
        for text in ("This is urgent.", "My name is Kevin Hart.", "My name is Kevin."):
            prompt(ws, text)
            assert ws.receive_json()["token"] == "Okay."
            assert ws.receive_json()["last"]
    assert looked == ["+15550001111"]
    assert client.portal.call(machine.snapshot, "CA123").adjustments["name_mismatch"] == 10


def test_caller_name_not_looked_up_for_non_us_or_when_disabled(client, monkeypatch):
    monkeypatch.setattr(twilio_webhooks, "lookup_line_type", lambda n: "mobile")
    looked = []
    monkeypatch.setattr(twilio_webhooks, "lookup_caller_name", lambda n: looked.append(n) or "ROBERT JONES")

    async def stream(history):
        yield "Okay."

    monkeypatch.setattr(ws_relay, "stream_reply", stream)
    for enabled, caller in (("1", "+447700900123"), ("", "+15550001111")):
        monkeypatch.setenv("LOOKUP_ENABLED", enabled)
        with connect(client) as ws:
            ws.send_json({"type": "setup", "callSid": "CA123", "sessionId": "VX123", "from": caller})
            ws.receive_json()
            prompt(ws, "My name is Kevin.")
            assert ws.receive_json()["token"] == "Okay."
            ws.receive_json()
    assert looked == []
