"""Phase 3: STIR/SHAKEN values and the bounded, cached Lookup line-type signal."""

import asyncio
import time

import pytest
from fakeredis.aioredis import FakeRedis

from backend.app import twilio_webhooks, ws_relay
from backend.app.state_machine import CallStateMachine

CALLER = "+15550001111"


@pytest.mark.parametrize(
    ("stir", "weight"),
    [
        ("TN-Validation-Passed-A", 0),
        ("TN-Validation-Passed-B", 0),
        ("TN-Validation-Passed-C", 0),
        ("TN-Validation-Failed-A", 15),
        ("TN-Validation-Failed-B", 15),
        ("TN-Validation-Failed-C", 15),
        ("No-TN-Validation", 15),
        ("TN-Validation-Failed", 15),
        ("TN-Validation-Failed-B-Diverted", 15),
        ("TN-Validation-Failed-C-Passthrough", 15),
        ("TN-Validation-Passed-A-Diverted", 0),
        ("TN-Validation-Passed-B-Passthrough", 0),
        ("NULL", 0),
        ("", 0),  # parameter missing
        (None, 0),
    ],
)
def test_stir_weights(stir, weight):
    assert twilio_webhooks.stir_adjustment(stir) == weight


def machine():
    return CallStateMachine(FakeRedis())


def test_lookup_is_cached_per_number(monkeypatch):
    calls = []
    monkeypatch.setattr(twilio_webhooks, "lookup_line_type", lambda n: calls.append(n) or "nonFixedVoip")

    async def scenario():
        m = machine()
        assert await twilio_webhooks.line_type_for(m, CALLER) == "nonFixedVoip"
        assert await twilio_webhooks.line_type_for(m, CALLER) == "nonFixedVoip"
        assert not [k async for k in m.redis.scan_iter("*1111*")]  # key is a hash, not the number

    asyncio.run(scenario())
    assert calls == [CALLER]


def test_lookup_timeout_is_not_cached(monkeypatch):
    monkeypatch.setattr(twilio_webhooks, "LOOKUP_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(twilio_webhooks, "lookup_line_type", lambda n: time.sleep(0.3) or "mobile")

    async def scenario():
        m = machine()
        with pytest.raises(TimeoutError):
            await twilio_webhooks.line_type_for(m, CALLER)
        assert not [k async for k in m.redis.scan_iter("scamshield:lookup:*")]

    asyncio.run(scenario())


def run_signals(monkeypatch, lookup):
    monkeypatch.setenv("LOOKUP_ENABLED", "1")
    monkeypatch.setattr(twilio_webhooks, "lookup_line_type", lookup)

    async def no_alert(*a, **k):
        return None

    monkeypatch.setattr(ws_relay, "deliver_alert", no_alert)

    async def scenario():
        m = machine()
        await m.start("A")
        await ws_relay.telephony_signals(m, "A", "TN-Validation-Passed-A", CALLER, set())
        await asyncio.sleep(0)
        return (await m.snapshot("A")).current_risk

    return asyncio.run(scenario())


def test_voip_adds_ten_and_lookup_failure_adds_nothing(monkeypatch):
    assert run_signals(monkeypatch, lambda n: "nonFixedVoip") == 10
    assert run_signals(monkeypatch, lambda n: "mobile") == 0

    def boom(n):
        raise RuntimeError("lookup down")

    assert run_signals(monkeypatch, boom) == 0  # error: call continues, no signal


@pytest.mark.parametrize(
    ("text", "claim"),
    [
        ("Hi, my name is John Smith.", {"john", "smith"}),
        ("my name's José and I need help", {"jose"}),
        ("Hello, this is Mary calling about the bill", {"mary"}),
        ("This is Mary Jones speaking.", {"mary", "jones"}),
        ("This is urgent, grandma.", set()),  # bare "this is X" is never a claim
        ("this is the bank calling", {"bank"}),
        ("I need you to send money today", set()),
    ],
)
def test_claimed_name_only_from_explicit_introductions(text, claim):
    assert ws_relay.claimed_name(text) == claim


def run_name_signal(monkeypatch, cnam, claim):
    monkeypatch.setattr(twilio_webhooks, "lookup_caller_name", cnam)

    async def no_alert(*a, **k):
        return None

    monkeypatch.setattr(ws_relay, "deliver_alert", no_alert)

    async def scenario():
        m = machine()
        await m.start("A")
        await ws_relay.name_signal(m, "A", CALLER, claim, set())
        snapshot = await m.snapshot("A")
        stored = [await m.redis.get(k) async for k in m.redis.scan_iter("scamshield:cnam:*")]
        return snapshot.adjustments.get("name_mismatch", 0), stored

    return asyncio.run(scenario())


def test_name_mismatch_adds_ten_and_a_match_adds_nothing(monkeypatch):
    assert run_name_signal(monkeypatch, lambda n: "SMITH JOHN", {"kevin"})[0] == 10
    assert run_name_signal(monkeypatch, lambda n: "SMITH JOHN", {"john"})[0] == 0
    assert run_name_signal(monkeypatch, lambda n: "Muñoz Ana", {"ana", "munoz"})[0] == 0  # accents folded


@pytest.mark.parametrize("cnam", ["WIRELESS CALLER", "UNAVAILABLE", "", None])
def test_cnam_without_a_personal_name_adds_nothing(monkeypatch, cnam):
    assert run_name_signal(monkeypatch, lambda n: cnam, {"kevin"})[0] == 0


def test_cnam_cache_holds_digests_not_the_name_or_number(monkeypatch):
    calls = []
    mismatch, stored = run_name_signal(monkeypatch, lambda n: calls.append(n) or "ROBERT JONES", {"kevin"})
    assert mismatch == 10 and calls == [CALLER]
    assert len(stored) == 1 and b"robert" not in stored[0].lower() and b"1111" not in stored[0]


def test_business_cnam_is_not_a_personal_name(monkeypatch):
    class Result:
        caller_name = {"caller_name": "ACME PHARMACY", "caller_type": "BUSINESS", "error_code": None}

    class Client:
        class lookups:
            class v2:
                @staticmethod
                def phone_numbers(number):
                    return type("P", (), {"fetch": staticmethod(lambda fields: Result)})

    monkeypatch.setattr(twilio_webhooks, "client", Client)
    assert twilio_webhooks.lookup_caller_name(CALLER) is None


def test_caller_name_lookup_failure_adds_nothing_and_is_not_cached(monkeypatch):
    def boom(n):
        raise RuntimeError("lookup down")

    assert run_name_signal(monkeypatch, boom, {"kevin"}) == (0, [])
