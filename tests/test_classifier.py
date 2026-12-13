import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fakeredis.aioredis import FakeRedis
from pydantic import ValidationError

from backend.app import classifier
from backend.app.classifier import POLICY_VERSION, Category, Classification, Signal, classify_turn, verify
from backend.app.security import redact
from backend.app.state_machine import CallStateMachine


def report(turn, *signals):
    return Classification(
        turn_id=turn,
        policy_version=POLICY_VERSION,
        uncertainty_note="Uncertain identity",
        signals=[Signal(category=c, turn_id=t, quote=q) for c, t, q in signals],
    )


def test_classifier_verifies_only_nonempty_quotes_in_cited_turn(monkeypatch):
    result = report(
        2,
        (Category.PAYMENT, 1, "GIFT card"),
        (Category.SECRECY, 2, "gift card"),
        (Category.URGENCY, 3, "now"),
        (Category.REMOTE, 1, "  "),
        (Category.AUTHORITY, 2, "fabricated"),
    )
    provider = MagicMock()
    provider.messages.parse = AsyncMock(return_value=SimpleNamespace(parsed_output=result, stop_reason="end_turn"))
    provider.with_options.return_value = provider
    monkeypatch.setattr(classifier, "anthropic_client", lambda: provider)
    monkeypatch.setenv("ANTHROPIC_CLASSIFIER_MODEL", "offline-model")
    verified = asyncio.run(classify_turn(2, {1: "Buy a gift   card.", 2: "Please call back."}))
    assert verified == report(2, (Category.PAYMENT, 1, "GIFT card"))
    assert provider.messages.parse.await_args.kwargs["output_format"] is Classification
    assert provider.with_options.call_args.kwargs == {"timeout": 8.0}
    # NFR-002.6 / ADR-015: the prompt explains the redaction marker and echoes the v2 policy.
    system = provider.messages.parse.await_args.kwargs["system"]
    assert "[redacted]" in system and POLICY_VERSION in system and "scamshield-v2" in system


def test_wrong_policy_stale_envelope_and_unstructured_routing_rejected():
    valid = report(2)
    with pytest.raises(ValueError):
        verify(valid, 3, {3: "later"})
    with pytest.raises(ValueError):
        verify(valid.model_copy(update={"policy_version": "unknown"}), 2, {2: "here"})
    with pytest.raises(ValidationError):
        Classification(**valid.model_dump(), transfer=True)
    with pytest.raises(ValidationError):
        Signal(category="custom", turn_id=2, quote="here")


# ADR-015: the policy bump makes any in-flight v1 classifier result fail closed.
def test_v1_policy_result_rejected():
    assert POLICY_VERSION == "scamshield-v2"
    with pytest.raises(ValueError):
        verify(report(1).model_copy(update={"policy_version": "scamshield-v1"}), 1, {1: "x"})
    assert verify(report(1), 1, {1: "x"}) == report(1)


# NFR-002.6: quotes are verified against the same redacted text the classifier saw.
def test_verify_against_redacted_turn():
    turns = {1: redact("my code is 048279")}
    assert turns == {1: "my code is [redacted]"}
    result = verify(
        report(1, (Category.URGENCY, 1, "code is [redacted]"), (Category.CREDENTIALS, 1, "048279")), 1, turns
    )
    assert result == report(1, (Category.URGENCY, 1, "code is [redacted]"))


def test_verified_categories_dedup_cap_and_reevaluation():
    async def scenario():
        m = CallStateMachine(FakeRedis())
        await m.start("call")
        turns = {1: "claim one"}
        await m.begin_turn("call")
        first = report(1, (Category.AUTHORITY, 1, "one"), (Category.AUTHORITY, 1, "claim"))
        assert (await m.apply_classification("call", first, turns)).current_risk == 25
        await m.begin_turn("call")
        turns[2] = "claim two"
        second = report(
            2,
            (Category.AUTHORITY, 1, "one"),
            (Category.AUTHORITY, 2, "two"),
            (Category.PAYMENT, 2, "two"),
            (Category.SECRECY, 2, "invented"),
        )
        assert (await m.apply_classification("call", second, turns)).current_risk == 55
        await m.begin_turn("call")
        turns[3] = "claim three"
        all_kinds = report(3, *((c, 3, "three") for c in Category))
        assert (await m.apply_classification("call", all_kinds, turns)).current_risk == 100
        await m.begin_turn("call")
        turns[4] = "clarification"
        last = await m.apply_classification("call", report(4), turns)
        assert (last.current_risk, last.peak_risk, last.state) == (0, 100, "CONTAINMENT")

    asyncio.run(scenario())


def test_reconnect_keeps_earlier_categories_and_rejects_late_result():
    async def scenario():
        store = FakeRedis()
        m = CallStateMachine(store)
        await m.start("call")
        await m.begin_turn("call")
        first = report(1, (Category.SECRECY, 1, "secret"))
        await m.apply_classification("call", first, {1: "secret"})
        worker = CallStateMachine(store)
        await worker.begin_turn("call")
        assert await m.apply_classification("call", report(1), {1: "secret"}) is None
        result = await worker.apply_classification("call", report(2, (Category.URGENCY, 2, "now")), {2: "now"})
        assert result.current_risk == 35

    asyncio.run(scenario())
