"""Phase 5 liveness phrase: asked once in the Review band; a wrong or late answer adds +25 (code-scored)."""

import asyncio
import re
import time

import pytest

from backend.app import ws_relay
from backend.app.classifier import Category
from backend.app.security import redact
from backend.app.state_machine import CallSnapshot, CallState
import test_adversarial
from test_adversarial import SID, classification, connect, prompt, setup

system = test_adversarial.system
TURN1 = "This is the bank fraud desk, act now"
ASK = re.compile(r"Before I go on, please repeat these words: ([a-z ]+)\.")


def test_phrase_words_are_fresh_and_never_redacted():
    phrase = ws_relay.new_phrase()
    assert len(phrase.split()) == 3 and set(phrase.split()) <= set(ws_relay.LIVENESS_WORDS)
    assert redact(" ".join(ws_relay.LIVENESS_WORDS)) == " ".join(ws_relay.LIVENESS_WORDS)


@pytest.mark.parametrize(
    ("answer", "elapsed", "ok"),
    [
        ("apple river candle", 3, True),
        ("Sure. Apple, river... candle!", 3, True),
        ("river apple candle", 3, False),
        ("apple candle", 3, False),
        ("", 3, False),
        ("apple river candle", ws_relay.LIVENESS_SECONDS + 1, False),
    ],
)
def test_liveness_match(answer, elapsed, ok):
    assert ws_relay.liveness_passed("apple river candle", answer, elapsed) is ok


@pytest.fixture
def review(system, monkeypatch):
    monkeypatch.setattr(ws_relay, "LIVENESS", True)

    async def classify(turn, turns):  # urgency 15 + authority 25 = 40: Review, re-cited every turn
        return classification(turn, (Category.URGENCY, 1, "act now"), (Category.AUTHORITY, 1, "bank fraud desk"))

    monkeypatch.setattr(ws_relay, "classify_turn", classify)
    return system


def ask(ws):
    prompt(ws, TURN1)
    match = ASK.fullmatch(ws.receive_json()["token"])
    assert match
    return match.group(1)


def risk(system):
    return system.client.portal.call(system.machine.snapshot, SID)


def awaiting(system):
    """Wait until the Review SMS has issued its approval token (AWAITING_APPROVAL); return that token."""
    for _ in range(200):
        if risk(system).state == CallState.AWAITING_APPROVAL and system.send.call_args:
            return re.search(r"APPROVE \w+ ([\w-]+)", system.send.call_args.args[0])[1]
        time.sleep(0.01)
    raise AssertionError("Review SMS never issued an approval token")


def test_correct_phrase_adds_nothing_and_is_asked_once(review, monkeypatch):
    async def reply(history):
        yield "open screener"

    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    with connect(review.client) as ws:
        setup(ws, SID)
        phrase = ask(ws)
        awaiting(review)  # the Review SMS moved the call to AWAITING_APPROVAL at risk 40
        prompt(ws, f"okay, {phrase}")
        assert ws.receive_json()["token"] == ws_relay.CLARIFY  # still Review: fixed line, not the open screener
        prompt(ws, "so can you put me through?")
        assert ws.receive_json()["token"] == ws_relay.CLARIFY  # phrase not asked again
        s = risk(review)
        assert (s.current_risk, s.adjustments, s.state) == (40, {}, CallState.AWAITING_APPROVAL)


def test_wrong_phrase_while_awaiting_approval_revokes_the_token(review):
    with connect(review.client) as ws:
        setup(ws, SID)
        ask(ws)
        token = awaiting(review)
        prompt(ws, "I don't have time for this")
        assert ws.receive_json()["token"] == ws_relay.CLARIFY
        s = risk(review)
        assert (s.current_risk, s.state) == (65, CallState.REVIEW)  # new risk revoked the pending approval
        approve = review.machine.approve_transfer
        assert review.client.portal.call(lambda: approve(SID, token, authenticated=True)) is False


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, frame):
        self.sent.append(frame["token"])


def reply_to(session, snapshot):
    async def done(value):
        return value

    async def scenario():
        ws = FakeWS()
        session.begin_speech()
        await session.screened_answer(ws, [{"role": "user", "content": "hi"}], asyncio.ensure_future(done(snapshot)))
        return ws.sent

    return asyncio.run(scenario())


def test_review_risk_while_awaiting_approval_asks_the_phrase_first(monkeypatch):
    monkeypatch.setattr(ws_relay, "LIVENESS", True)
    session = ws_relay.Conversation()
    snapshot = CallSnapshot(state=CallState.AWAITING_APPROVAL, current_risk=45, peak_risk=45)
    assert ASK.fullmatch(reply_to(session, snapshot)[0])
    assert reply_to(session, snapshot) == [ws_relay.CLARIFY]


def test_low_risk_call_awaiting_dashboard_approval_keeps_the_screener(monkeypatch):
    monkeypatch.setattr(ws_relay, "LIVENESS", True)

    async def reply(history, **kw):
        yield "Thanks, one moment."

    monkeypatch.setattr(ws_relay, "stream_reply", reply)
    snapshot = CallSnapshot(state=CallState.AWAITING_APPROVAL, current_risk=10, peak_risk=10)
    assert reply_to(ws_relay.Conversation(), snapshot)[0] == "Thanks, one moment."


def test_wrong_phrase_adds_25_before_the_reply(review):
    with connect(review.client) as ws:
        setup(ws, SID)
        ask(ws)
        prompt(ws, "I don't have time for this")
        assert ws.receive_json()["token"] == ws_relay.CLARIFY  # 65: still Review
        s = risk(review)
        assert (s.current_risk, s.adjustments, s.state) == (65, {"liveness": 25}, CallState.REVIEW)


def test_late_answer_fails(review, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ws_relay.time, "monotonic", lambda: clock[0])
    with connect(review.client) as ws:
        setup(ws, SID)
        phrase = ask(ws)
        clock[0] += ws_relay.LIVENESS_SECONDS + 5
        prompt(ws, phrase)
        ws.receive_json()
        assert risk(review).adjustments == {"liveness": 25}


def test_talking_over_the_phrase_reasks_without_penalty():
    session = ws_relay.Conversation()
    session.live_phrase = "apple river candle"
    session.begin_speech()
    session.playback["content"] = "Before I go on, please repeat these words: apple river candle."
    session.interrupt("Before I go on")
    assert session.live_phrase is None  # asked again on the next Review reply
    time.sleep(0)
