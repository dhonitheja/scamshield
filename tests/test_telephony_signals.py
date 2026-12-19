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
