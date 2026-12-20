import asyncio
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from redis.asyncio.client import Pipeline
from redis.exceptions import RedisError, WatchError

from backend.app import state_machine
from backend.app.classifier import Category
from backend.app.state_machine import CallState, CallStateMachine
from test_adversarial import classification


async def assess(machine, score, *, sid="A", new_risk=False):
    turn = await machine.begin_turn(sid)
    return await machine.apply_risk(sid, turn, score, new_risk=new_risk)


@pytest.mark.parametrize(
    "score,state",
    [(0, "SCREENING"), (39, "SCREENING"), (40, "REVIEW"), (69, "REVIEW"), (70, "CONTAINMENT"), (100, "CONTAINMENT")],
)
def test_risk_bands(score, state):
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.start("A")
        assert (await assess(machine, score)).state == state

    asyncio.run(scenario())


def test_high_risk_survives_reconnect_and_later_low_risk():
    async def scenario():
        redis = FakeRedis()
        machine = CallStateMachine(redis)
        await machine.start("A")
        await assess(machine, 45)
        assert await machine.claim_alert("A", "Review")
        assert not await machine.claim_alert("A", "Review")
        token = await machine.issue_approval("A")
        await assess(machine, 75)
        worker = CallStateMachine(redis)
        assert (await worker.start("A")).state == CallState.CONTAINMENT
        assert await worker.claim_alert("A", "Urgent")
        assert not await machine.claim_alert("A", "Urgent")
        s = await assess(worker, 0)
        assert (s.current_risk, s.peak_risk, s.state) == (0, 75, CallState.CONTAINMENT)
        with pytest.raises(ValueError):
            await worker.issue_approval("A")
        assert not await worker.approve_transfer("A", token, authenticated=True)

    asyncio.run(scenario())


def test_replacement_binding_authentication_and_atomic_single_use():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        for sid in ("A", "B"):
            await machine.start(sid)
            await assess(machine, 0, sid=sid)
        old = await machine.issue_approval("A")
        token = await machine.issue_approval("A")
        await machine.issue_approval("B")
        assert not await machine.approve_transfer("B", token, authenticated=True)
        assert not await machine.approve_transfer("A", old, authenticated=True)
        assert not await machine.approve_transfer("A", token, authenticated=False)
        results = await asyncio.gather(*(machine.approve_transfer("A", token, authenticated=True) for _ in range(4)))
        assert sum(results) == 1
        assert (await machine.start("A")).state == CallState.APPROVED_TRANSFER

    asyncio.run(scenario())


def test_unassessed_turn_stale_result_and_new_evidence_at_same_score():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.start("A")
        await assess(machine, 25)
        token = await machine.issue_approval("A")
        old = await machine.begin_turn("A")
        latest = await machine.begin_turn("A")
        assert await machine.apply_risk("A", old, 0) is None
        assert not await machine.approve_transfer("A", token, authenticated=True)
        with pytest.raises(ValueError):
            await machine.issue_approval("A")
        await machine.apply_risk("A", latest, 25, new_risk=True)
        assert await machine.apply_risk("A", latest, 100) is None
        assert not await machine.approve_transfer("A", token, authenticated=True)

    asyncio.run(scenario())


def test_expired_or_closed_approvals_fail():
    async def scenario():
        machine = CallStateMachine(FakeRedis(), token_ttl=1)
        await machine.start("A")
        await assess(machine, 40)
        expired = await machine.issue_approval("A")
        await asyncio.sleep(1.05)
        assert not await machine.approve_transfer("A", expired, authenticated=True)
        assert (await machine.start("A")).state == CallState.REVIEW
        token = await machine.issue_approval("A")
        await machine.close_message("A")
        assert not await machine.approve_transfer("A", token, authenticated=True)
        assert (await machine.start("A")).state == CallState.MESSAGE_CLOSED
        with pytest.raises(ValueError):
            await machine.begin_turn("A")

    asyncio.run(scenario())


# FR-015.1 AC-3 (CS-004 item 5): close_message(unless_rose=True) skips while Rose is live, closes once its
# deadline is reached; the default call stays unguarded so caregiver hangup still ends a Rose call.
def test_close_message_unless_rose_guard(monkeypatch):
    now = [1000]
    monkeypatch.setattr(state_machine, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.delenv("ROSE_DURATION_SECONDS", raising=False)

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        for sid in ("A", "B"):
            await machine.attach(sid, "relay")
            await assess(machine, 75, sid=sid)
            assert (await machine.set_rose(sid, enabled=True)).rose_deadline == 1060
        now[0] = 1030
        kept = await machine.close_message("A", relay_id="relay", unless_rose=True)
        assert (kept.state, kept.rose_deadline) == (CallState.CONTAINMENT, 1060)
        assert await machine.snapshot("A") == kept
        now[0] = 1060
        assert (await machine.snapshot("A")).rose_active
        closed = await machine.close_message("A", relay_id="relay", unless_rose=True)
        assert (closed.state, closed.rose_deadline) == (CallState.MESSAGE_CLOSED, None)
        now[0] = 1060
        assert (await machine.close_message("B")).state == CallState.MESSAGE_CLOSED

    asyncio.run(scenario())


# FR-014.3 AC-1, FR-014.2 AC-2 (CS-004 item 8, ADR-013): external close detaches the relay, revokes approval and
# clears Rose; a repeat returns None (no write, no second event); the stale relay's finally then sees a detached
# snapshot and will not publish; an unknown SID raises instead of creating state.
def test_close_message_external_is_idempotent_and_detaches():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.attach("A", "relay")
        await assess(machine, 75)
        await machine.set_rose("A", enabled=True, duration_seconds=60)
        closed = await machine.close_message("A", external=True)
        assert (closed.state, closed.relay_id, closed.rose_active) == (CallState.MESSAGE_CLOSED, None, False)
        assert await machine.snapshot("A") == closed
        assert await machine.close_message("A", external=True) is None
        assert await machine.snapshot("A") == closed
        stale = await machine.close_message("A", relay_id="relay")
        assert stale.relay_id != "relay"
        assert stale.state == CallState.MESSAGE_CLOSED
        with pytest.raises(ValueError):
            await machine.begin_turn("A", relay_id="relay")

        await machine.start("B")
        await assess(machine, 40, sid="B")
        token = await machine.issue_approval("B")
        assert (await machine.close_message("B", external=True)).state == CallState.MESSAGE_CLOSED
        assert not await machine.approve_transfer("B", token, authenticated=True)

        with pytest.raises(KeyError):
            await machine.close_message("missing", external=True)
        with pytest.raises(KeyError):
            await machine.snapshot("missing")
        with pytest.raises(ValueError):
            await machine.close_message("", external=True)

    asyncio.run(scenario())


# FR-006 regression: the default close_message is unchanged by the external keyword (re-close returns a snapshot,
# relay_id is kept).
def test_close_message_default_unchanged():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.attach("A", "relay")
        first = await machine.close_message("A")
        assert (first.state, first.relay_id) == (CallState.MESSAGE_CLOSED, "relay")
        again = await machine.close_message("A", relay_id="relay")
        assert again is not None and again.relay_id == "relay"

    asyncio.run(scenario())


# NFR-003.7, FR-008.2 AC-1 (ADR-014): release_alert undoes a claim so a later turn can re-send; it is idempotent,
# a no-op on a closed call, rejects unknown bands and never creates state for an unknown SID.
def test_release_alert_reclaims_and_skips_closed_calls():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.start("A")
        await assess(machine, 45)
        assert await machine.claim_alert("A", "Review") is True
        assert await machine.claim_alert("A", "Review") is False
        await machine.release_alert("A", "Review")
        await machine.release_alert("A", "Review")  # idempotent
        assert (await machine.snapshot("A")).review_alert_claimed is False
        assert await machine.claim_alert("A", "Review") is True

        await assess(machine, 75)
        assert await machine.claim_alert("A", "Urgent") is True
        await machine.release_alert("A", "Urgent")
        assert (await machine.snapshot("A")).urgent_alert_claimed is False
        assert await machine.claim_alert("A", "Urgent") is True

        await machine.close_message("A")
        await machine.release_alert("A", "Urgent")
        await machine.release_alert("A", "Review")
        closed = await machine.snapshot("A")
        assert closed.urgent_alert_claimed is True and closed.review_alert_claimed is True
        assert await machine.claim_alert("A", "Urgent") is False

        with pytest.raises(ValueError):
            await machine.release_alert("A", "Other")
        with pytest.raises(KeyError):
            await machine.release_alert("missing", "Review")
        with pytest.raises(KeyError):
            await machine.snapshot("missing")  # no state was created

    asyncio.run(scenario())


def state_keys(sid):
    tag = hashlib.sha256(sid.encode()).hexdigest()
    return f"scamshield:{{{tag}}}:state", f"scamshield:{{{tag}}}:approval"


def watch_failures(monkeypatch, n=None, ceiling=1000):
    """Make every _update transaction lose WATCH (n=None) or lose it n times, then commit for real.

    Only _update uses pipelines, so plain commands are unaffected. The ceiling turns an unbounded retry loop
    into a fast failure instead of a hang. Jitter is zeroed (raising=False: lands with the code).
    """
    original = Pipeline.execute
    calls = []

    async def execute(self, *args, **kwargs):
        calls.append(1)
        if len(calls) > ceiling:
            raise AssertionError("unbounded WATCH retry loop")
        if n is None or len(calls) <= n:
            raise WatchError("contended")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(Pipeline, "execute", execute)
    monkeypatch.setattr(state_machine, "random", SimpleNamespace(uniform=lambda a, b: 0), raising=False)
    return calls


# NFR-004.5 / US-019 AC-2 (ADR-016): every state write sets the TTL and refreshes it (the read path too); the
# module global is read at call time; the approval TTL stays token_ttl; an expired state key is an unknown call.
def test_state_ttl_set_and_refreshed_on_every_write(monkeypatch):
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        key, token_key = state_keys("A")
        await machine.start("A")
        assert 86400 - 5 < await machine.redis.ttl(key) <= 86400
        await machine.redis.expire(key, 5)
        await machine.snapshot("A")
        assert 86400 - 5 < await machine.redis.ttl(key) <= 86400
        monkeypatch.setattr(state_machine, "CALL_STATE_TTL_SECONDS", 700, raising=False)
        await machine.snapshot("A")
        assert 600 < await machine.redis.ttl(key) <= 700
        await assess(machine, 0)
        await machine.issue_approval("A")
        assert 0 < await machine.redis.ttl(token_key) <= machine.token_ttl
        await machine.redis.delete(key)  # simulated expiry
        with pytest.raises(KeyError):
            await machine.snapshot("A")
        assert await machine.redis.exists(key) == 0  # a read never recreates state

    asyncio.run(scenario())


# NFR-004.5 (ADR-008/016): CALL_STATE_TTL_SECONDS defaults to 86400 and must be an integer > 600 (outlives the
# Rose budget); invalid values raise, never silently fall back to "never expire".
def test_call_state_ttl_env_bounds(monkeypatch):
    monkeypatch.delenv("CALL_STATE_TTL_SECONDS", raising=False)
    assert state_machine.call_state_ttl() == 86400
    monkeypatch.setenv("CALL_STATE_TTL_SECONDS", "601")
    assert state_machine.call_state_ttl() == 601
    for value in ("600", "0", "-5", "abc", ""):
        monkeypatch.setenv("CALL_STATE_TTL_SECONDS", value)
        with pytest.raises(ValueError):
            state_machine.call_state_ttl()


# NFR-004.5: an invalid CALL_STATE_TTL_SECONDS fails at import (fail-fast, like DISCONNECT_DELAY_SECONDS).
def test_invalid_call_state_ttl_fails_at_import():
    root = Path(__file__).resolve().parents[1]
    for value, ok in (("600", False), ("abc", False), ("601", True)):
        env = {**os.environ, "CALL_STATE_TTL_SECONDS": value}
        result = subprocess.run(
            [sys.executable, "-c", "import backend.app.state_machine"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert (result.returncode == 0) is ok, (value, result.stderr[-500:])
        if not ok:
            assert "ValueError" in result.stderr


# NFR-004.8 / US-019 AC-2, FR-006 (ADR-002/016): WatchError exhaustion stops after exactly MAX_WATCH_RETRIES and
# raises StateContention (a RedisError, so the relay's 1011 path catches it); nothing is committed.
def test_watch_retries_bounded_then_state_contention(monkeypatch):
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        key, token_key = state_keys("A")
        await machine.start("A")
        await assess(machine, 0)
        before = await machine.redis.get(key)
        calls = watch_failures(monkeypatch)
        with pytest.raises(state_machine.StateContention) as raised:
            await machine.snapshot("A")
        assert isinstance(raised.value, RedisError)
        assert "A" not in str(raised.value).split()  # message carries no SID
        assert len(calls) == state_machine.MAX_WATCH_RETRIES == 10
        assert await machine.redis.get(key) == before
        with pytest.raises(state_machine.StateContention):
            await machine.issue_approval("A")
        assert len(calls) == 20
        assert await machine.redis.exists(token_key) == 0
        assert await machine.redis.get(key) == before

    asyncio.run(scenario())


# NFR-004.8 boundary: losing WATCH 9 times still commits on the 10th (last allowed) attempt.
def test_watch_retry_recovers_before_limit(monkeypatch):
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.start("A")
        calls = watch_failures(monkeypatch, n=9)
        assert await machine.begin_turn("A") == 1
        assert len(calls) == 10
        monkeypatch.undo()
        assert (await machine.snapshot("A")).turn_id == 1

    asyncio.run(scenario())


# NFR-004.4 / US-019 AC-1 (ADR-016): a machine closes only a client it owns; from_env shares the lifespan client
# without ownership, and falls back to an owned connect() client outside the app.
def test_client_ownership(monkeypatch):
    owned = FakeRedis()
    owned.aclose = AsyncMock()
    machine = CallStateMachine(owned)
    assert machine.owns_client is True
    asyncio.run(machine.aclose())
    owned.aclose.assert_awaited_once()

    shared = FakeRedis()
    shared.aclose = AsyncMock()
    asyncio.run(CallStateMachine(shared, owns_client=False).aclose())
    monkeypatch.setattr(state_machine, "shared_redis", shared, raising=False)
    machine = CallStateMachine.from_env()
    assert machine.redis is shared and machine.owns_client is False
    asyncio.run(machine.aclose())
    shared.aclose.assert_not_awaited()

    sentinel = FakeRedis()
    monkeypatch.setattr(state_machine, "shared_redis", None)
    monkeypatch.setattr(state_machine, "connect", lambda: sentinel, raising=False)
    machine = CallStateMachine.from_env()
    assert machine.redis is sentinel and machine.owns_client is True


# NFR-004.6 / ADR-005: when the relay prunes caller_turns, evidence from turns outside the window is kept and
# risk never drops (sticky ratchet under pruning).
def test_pruned_window_keeps_earlier_evidence():
    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.start("A")
        first = await machine.begin_turn("A")
        text = "please send gift cards today"
        result = classification(first, (Category.PAYMENT, first, "send gift cards"))
        high = await machine.apply_classification("A", result, {first: text})
        assert high.evidence == {Category.PAYMENT.value: first} and high.current_risk == 30
        for _ in range(3):
            await machine.begin_turn("A")
        latest = await machine.begin_turn("A")
        later = await machine.apply_classification("A", classification(latest), {latest: "ok thanks"})
        assert later.assessed_turn == latest
        assert later.evidence == {Category.PAYMENT.value: first}
        assert (later.current_risk, later.peak_risk) == (30, 30)

    asyncio.run(scenario())


# FR-007.2 AC-2: approval token TTL must be an int in 1-300 s; anything else fails at construction.
@pytest.mark.parametrize("ttl", [0, 301, -1, 1.5, "120", True])
def test_approval_ttl_bounds_rejected(ttl):
    with pytest.raises(ValueError, match="Approval TTL"):
        CallStateMachine(FakeRedis(), token_ttl=ttl)


@pytest.mark.parametrize("ttl", [1, 300])
def test_approval_ttl_bounds_accepted(ttl):
    assert CallStateMachine(FakeRedis(), token_ttl=ttl).token_ttl == ttl


# The relay used to re-read state after a refused turn; a transfer revert in between dropped the call (1008).
# The refusal reason now comes from begin_turn's own transaction.
def test_begin_turn_reports_transfer_in_flight_atomically():
    from backend.app.state_machine import TransferInFlight

    async def scenario():
        machine = CallStateMachine(FakeRedis())
        await machine.attach("CA1", "relay")
        await machine.apply_risk("CA1", await machine.begin_turn("CA1", relay_id="relay"), 10)
        token = await machine.issue_approval("CA1")
        assert await machine.approve_transfer("CA1", token, authenticated=True)
        with pytest.raises(TransferInFlight):
            await machine.begin_turn("CA1", relay_id="relay")
        await machine.cancel_transfer("CA1")
        assert await machine.begin_turn("CA1", relay_id="relay") == 2  # the refused turn committed nothing
        await machine.close_message("CA1")
        with pytest.raises(ValueError) as closed:
            await machine.begin_turn("CA1", relay_id="relay")
        assert not isinstance(closed.value, TransferInFlight)

    asyncio.run(scenario())
