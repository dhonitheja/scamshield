"""NFR-004 items 4-8 / US-019 AC-1, AC-2 (ADR-016, PLAN-005): one lifespan Redis client, bounded WATCH retries
with a fail-safe StateContention mapping, and caps on caller turns, LLM history and prompt length."""

import hashlib
import json
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import dashboard_api, events, state_machine, twilio_webhooks, ws_relay
from backend.app.classifier import Category
from backend.app.main import app
from backend.app.state_machine import CallState, CallStateMachine
from test_adversarial import FAMILY, LINE, SENIOR, SID, classification, connect, prompt, setup, signed
from test_state_machine import state_keys, watch_failures

DASHBOARD = {"Authorization": "Bearer test-family"}


@pytest.fixture
def env(monkeypatch):
    # Env shape of test_status_callback.system; Twilio REST and the LLMs are always stubbed.
    for key, value in {
        "PUBLIC_BASE_URL": "https://demo.test",
        "TWILIO_AUTH_TOKEN": "test-secret",
        "CAREGIVER_PHONE_NUMBER": FAMILY,
        "TWILIO_PHONE_NUMBER": LINE,
        "SENIOR_PHONE_NUMBER": SENIOR,
        "DASHBOARD_TOKEN": "test-family",
    }.items():
        monkeypatch.setenv(key, value)
    send, update = Mock(), Mock()
    monkeypatch.setattr(twilio_webhooks, "send_sms", send)
    monkeypatch.setattr(twilio_webhooks, "update_call", update)
    monkeypatch.setattr(ws_relay, "update_call", update)
    monkeypatch.setattr(twilio_webhooks, "TWILIO_RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(ws_relay, "CONTROL_POLL_SECONDS", 0.02)
    monkeypatch.setattr(ws_relay, "SILENCE_SECONDS", 3)

    async def benign(turn, turns):
        return classification(turn)

    async def reply(history, **_):
        yield "ok"

    monkeypatch.setattr(ws_relay, "classify_turn", benign)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    return SimpleNamespace(send=send, update=update)


@pytest.fixture
def lifespan_redis(monkeypatch, env):
    """The lifespan's connect() returns one spied FakeRedis; from_env is NOT patched (real shared-client path)."""
    fake = FakeRedis()
    fake.aclose = AsyncMock(wraps=fake.aclose)
    connects = []

    def connect_once():
        connects.append(1)
        return fake

    monkeypatch.setattr(state_machine, "connect", connect_once, raising=False)
    monkeypatch.setattr(state_machine, "shared_redis", None, raising=False)
    return SimpleNamespace(fake=fake, connects=connects, aclose=fake.aclose, **vars(env))


@pytest.fixture
def system(monkeypatch, env):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, machine=machine, redis=machine.redis, call=client.portal.call, **vars(env))


def status(client, sid, call_status="completed"):
    fields = {"CallSid": sid, "CallStatus": call_status}
    return client.post("/twilio/status", data=fields, headers=signed("https://demo.test/twilio/status", fields))


def sms(client, body):
    fields = {"From": FAMILY, "To": LINE, "Body": body}
    return client.post("/twilio/sms", data=fields, headers=signed("https://demo.test/twilio/sms", fields))


def empty_twiml(response):
    return response.status_code == 200 and response.text == "<Response/>"


def raw_state(call, redis, sid=SID):
    raw = call(redis.get, state_keys(sid)[0])
    return None if raw is None else json.loads(raw)


def stream_payloads(call, redis):
    return [json.loads(f.get(b"event", f.get("event"))) for _, f in call(redis.xrange, events.STREAM)]


def user_transcripts(call, redis):
    return [
        p["transcript"]["text"] for p in stream_payloads(call, redis) if p.get("transcript", {}).get("role") == "user"
    ]


def finish_reply(ws):
    assert ws.receive_json() == {"type": "text", "token": "ok", "last": False}
    assert ws.receive_json() == {"type": "text", "token": "", "last": True}


# NFR-004.4 / US-019 AC-1: the lifespan creates exactly one client inside the running loop, every request shares it
# via from_env, no request closes it, and shutdown closes it once and clears the global.
def test_lifespan_creates_one_shared_client_and_closes_once(lifespan_redis):
    s = lifespan_redis
    with TestClient(app) as client:
        assert getattr(state_machine, "shared_redis", None) is s.fake
        client.portal.call(CallStateMachine(s.fake, owns_client=False).start, SID)
        assert status(client, SID).status_code == 204
        assert status(client, "CA-unknown").status_code == 204
        assert client.post("/api/calls/X/rose", json={"enabled": True}, headers=DASHBOARD).status_code == 404
        assert raw_state(client.portal.call, s.fake)["state"] == CallState.MESSAGE_CLOSED
        assert raw_state(client.portal.call, s.fake, "CA-unknown") is None
        assert len(s.connects) == 1
        s.aclose.assert_not_awaited()
    s.aclose.assert_awaited_once()
    assert state_machine.shared_redis is None


# NFR-004.4 / US-019 AC-1 (shared-client hazard): a full relay session and an SMS webhook leave the shared client
# open (aclose on a shared client would kill other relays' in-use connections); it still serves commands.
def test_relay_and_webhooks_do_not_close_shared_client(lifespan_redis):
    s = lifespan_redis
    with TestClient(app) as client:
        with connect(client) as ws:
            setup(ws, SID)
            prompt(ws, "Hello, I am calling about the library book.")
            finish_reply(ws)
        for _ in range(150):  # bounded wait (<= 3 s) for the relay finally, as in test_status_callback
            if (raw_state(client.portal.call, s.fake) or {}).get("state") == CallState.MESSAGE_CLOSED:
                break
            time.sleep(0.02)
        assert empty_twiml(sms(client, "HANGUP ABCDEF0123"))
        s.aclose.assert_not_awaited()
        assert raw_state(client.portal.call, s.fake)["state"] == CallState.MESSAGE_CLOSED
        s.update.assert_not_called()
    s.aclose.assert_awaited_once()


@pytest.fixture
def dashboard(monkeypatch, env):
    monkeypatch.setattr(state_machine, "random", SimpleNamespace(uniform=lambda a, b: 0), raising=False)
    machine = CallStateMachine(FakeRedis())
    app.dependency_overrides[dashboard_api.get_machine] = lambda: machine
    try:
        with TestClient(app, headers=DASHBOARD) as client:
            yield SimpleNamespace(client=client, machine=machine, call=client.portal.call, **vars(env))
    finally:
        app.dependency_overrides.pop(dashboard_api.get_machine)


# FR-012 / NFR-004.8: StateContention on a dashboard action is 503 + Retry-After: 1 and grants nothing (no transfer,
# no Rose); FR-010 / A-1: a hangup under contention still ends the call (204, update_call status=completed).
def test_dashboard_contention_returns_503(dashboard, monkeypatch):
    d = dashboard

    async def eligible():
        # A: assessed screening call (eligible for a transfer token); B: contained live call (eligible for Rose).
        # Transitions that refuse an action raise before EXEC (409), so contention needs eligible state to show.
        for sid, risk in (("A", 0), ("B", 75)):
            await d.machine.attach(sid, "relay")
            await d.machine.apply_risk(sid, await d.machine.begin_turn(sid), risk)

    d.call(eligible)
    hangup_credential = d.client.post("/api/calls/A/token", json={"action": "hangup"}).json()
    before = raw_state(d.call, d.machine.redis, "A"), raw_state(d.call, d.machine.redis, "B")
    watch_failures(monkeypatch)
    for path, body in (
        ("/api/calls/A/token", {"action": "hangup"}),
        ("/api/calls/A/token", {"action": "transfer"}),
        ("/api/calls/A/transfer", {"token": "x"}),
        ("/api/calls/B/rose", {"enabled": True}),
    ):
        response = d.client.post(path, json=body)
        assert response.status_code == 503, path
        assert response.headers["Retry-After"] == "1"
        assert "token" not in response.text
    d.update.assert_not_called()
    assert (raw_state(d.call, d.machine.redis, "A"), raw_state(d.call, d.machine.redis, "B")) == before
    assert d.call(d.machine.redis.exists, state_keys("A")[1]) == 0  # no approval digest was committed
    assert d.client.post("/api/calls/A/hangup", json=hangup_credential).status_code == 204
    d.update.assert_called_once_with("A", status="completed")


def code_key(code):
    return twilio_webhooks.code_key(code)


# FR-009.6 / FR-010 / NFR-004.8 (security: contention never grants authority): APPROVE under contention returns the
# uniform empty TwiML, never transfers and consumes nothing (code and approval digest kept, so it can be resent);
# HANGUP under contention still ends the call.
def test_sms_contention_is_fail_safe(system, monkeypatch):
    m = system.machine

    async def review():
        await m.start(SID)
        await m.apply_risk(SID, await m.begin_turn(SID), 45)
        token = await m.issue_approval(SID)
        await m.redis.set(code_key("AAAAAAAAAA"), SID, ex=120)
        await m.redis.set(code_key("BBBBBBBBBB"), SID, ex=120)
        return token

    token = system.call(review)
    before = raw_state(system.call, system.redis)
    assert before["state"] == CallState.AWAITING_APPROVAL
    watch_failures(monkeypatch)
    assert empty_twiml(sms(system.client, f"APPROVE AAAAAAAAAA {token}"))
    system.update.assert_not_called()
    assert system.call(system.redis.exists, code_key("AAAAAAAAAA")) == 1
    assert system.call(system.redis.exists, state_keys(SID)[1]) == 1
    assert raw_state(system.call, system.redis) == before
    assert empty_twiml(sms(system.client, "HANGUP BBBBBBBBBB"))
    system.update.assert_called_once_with(SID, status="completed")
    assert all("twiml" not in c.kwargs for c in system.update.call_args_list)
    monkeypatch.undo()
    assert system.call(lambda: m.approve_transfer(SID, token, authenticated=True)) is True  # still redeemable


# FR-014 / ADR-013 / NFR-004.8: contention on /twilio/status is a 500 (Twilio retries), never a false close: state
# unchanged and no closing event published.
def test_status_callback_contention_returns_500(env, monkeypatch):
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with TestClient(app, raise_server_exceptions=False) as client:  # one client: the lifespan is not reentrant
        call = client.portal.call
        call(machine.attach, SID, "relay")
        before = raw_state(call, machine.redis)
        watch_failures(monkeypatch)
        assert status(client, SID).status_code == 500
        assert raw_state(call, machine.redis) == before
        assert not [p for p in stream_payloads(call, machine.redis) if p["state"] == CallState.MESSAGE_CLOSED]


# NFR-003 / ADR-016 relay fail-closed: StateContention on the control poll closes the socket with 1011, the
# contended teardown does not escape the handler, the owned client is still closed, and nothing is transferred.
def test_relay_state_contention_closes_1011(system, monkeypatch):
    system.machine.redis.aclose = AsyncMock(wraps=system.machine.redis.aclose)
    with connect(system.client) as ws:
        setup(ws, SID)
        watch_failures(monkeypatch)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1011
    system.machine.redis.aclose.assert_awaited_once()
    assert all("twiml" not in c.kwargs for c in system.update.call_args_list)


# NFR-004.3 / ADR-003: StateContention inside assess (apply_classification) leaves the turn unassessed and the
# caller hears the fixed FALLBACK line, never a streamed or transfer reply.
def test_assessment_contention_falls_back(system, monkeypatch):
    # Targeted (not a global execute patch) so the control poll cannot race the reply with a 1011 close.
    contended = AsyncMock(side_effect=state_machine.StateContention("call state contended"))
    monkeypatch.setattr(system.machine, "apply_classification", contended)
    with connect(system.client) as ws:
        setup(ws, SID)
        prompt(ws, "Hello there")
        assert ws.receive_json() == {"type": "text", "token": ws_relay.FALLBACK, "last": True}
    contended.assert_awaited_once()
    system.update.assert_not_called()


# NFR-004.6 / NFR-004.7 / US-019 AC-2: caller_turns keeps at most MAX_CALLER_TURNS (oldest dropped, latest always
# kept), history is capped and starts with a user turn once the cap is exceeded, a long prompt is cut to
# MAX_PROMPT_CHARS everywhere, and evidence from a pruned turn keeps the risk (never lowered).
def test_relay_caps_turns_history_and_prompt(system, monkeypatch):
    monkeypatch.setattr(ws_relay, "MAX_CALLER_TURNS", 3, raising=False)
    monkeypatch.setattr(ws_relay, "MAX_HISTORY_MESSAGES", 4, raising=False)
    seen, contexts = [], []

    async def classify(turn, turns):
        seen.append((turn, dict(turns)))
        if 1 in turns:  # the model re-reports evidence while the turn is in its window
            return classification(turn, (Category.PAYMENT, 1, "send gift cards"))
        return classification(turn)

    async def reply(history, **_):
        contexts.append([dict(entry) for entry in history])
        yield "ok"

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    with connect(system.client) as ws:
        setup(ws, SID)
        for text in ["please send gift cards", "second", "third", "fourth", "fifth", "bb " * 1000]:
            prompt(ws, text)
            finish_reply(ws)
        snapshot = system.call(system.machine.snapshot, SID)
    assert [turn for turn, _ in seen] == [1, 2, 3, 4, 5, 6]
    for turn, turns in seen:
        assert len(turns) <= 3 and max(turns) == turn
    assert sorted(seen[-1][1]) == [4, 5, 6]
    assert seen[-1][1][6] == ("bb " * 1000)[:1000]
    for index, history in enumerate(contexts):
        assert len(history) <= 4
        # Turn k (1-based) has 2k entries before trimming (greeting + k-1 exchanges + the new user turn): the cap
        # of 4 is first exceeded at turn 3; below the cap the greeting may still lead (orchestrator decision).
        if index >= 2:
            assert history[0]["role"] == "user"
    assert contexts[-1][-1] == {"role": "user", "content": ("bb " * 1000)[:1000]}
    texts = user_transcripts(system.call, system.redis)
    assert max(map(len, texts)) == 1000 and ("bb " * 1000)[:1000] in texts
    assert snapshot.evidence == {Category.PAYMENT.value: 1}
    assert (snapshot.current_risk, snapshot.peak_risk) == (30, 30)


# NFR-004.7 / NFR-002 / ADR-015 (security): redaction runs before truncation, so a phone number straddling the
# 1000-char cut leaves no unredacted digit fragment in the classifier input, LLM history or SSE transcript.
def test_prompt_truncated_after_redaction(system, monkeypatch):
    text = "a" * 990 + " call 555-123-4567"  # number spans chars 996-1007; truncate-first would keep "555-"
    seen, contexts = [], []

    async def classify(turn, turns):
        seen.append(dict(turns))
        return classification(turn)

    async def reply(history, **_):
        contexts.append(history)
        yield "ok"

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    with connect(system.client) as ws:
        setup(ws, SID)
        prompt(ws, text)
        finish_reply(ws)
    stored = seen[0][1]
    assert len(stored) <= 1000 and stored.startswith("a" * 990 + " call ")
    published = user_transcripts(system.call, system.redis)
    for value in (stored, contexts[0][-1]["content"], *published):
        assert not re.search(r"\d", value), value


@pytest.mark.parametrize(
    "prompt",
    ["1" * 1990 + " john@example.com", "1" * 1991 + " SSN 123-45-6789", "x" * 2500],
    ids=["email_at_2000", "ssn_at_2000", "no_whitespace"],
)
def test_pre_slice_cut_never_leaks_partial_pii(prompt):
    # NFR-004.7 / NFR-002: a PII token cut by the 2x pre-slice is dropped, not stored half-redacted.
    clean = ws_relay.clean_prompt(prompt)
    assert len(clean) <= ws_relay.MAX_PROMPT_CHARS
    for fragment in ("john", "exam", "123-", "45-"):
        assert fragment not in clean
