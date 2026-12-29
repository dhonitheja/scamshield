import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis.aioredis import FakeRedis
from redis.exceptions import ConnectionError as RedisUnavailable

from backend.app import transfer_guard as guard, twilio_webhooks as hooks
from backend.app.state_machine import CallStateMachine, CallState


@pytest.fixture
def guarded(monkeypatch):
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.setenv("TRANSFER_GUARD", "0")
    monkeypatch.setenv("SENIOR_PHONE_NUMBER", "+14155550003")
    monkeypatch.setenv("TRANSFER_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("WHISPER_BRIDGE", "0")
    monkeypatch.setattr(hooks, "update_call", Mock())
    monkeypatch.setattr(hooks, "publish_call", AsyncMock())
    return CallStateMachine(FakeRedis())


async def eligible(machine, sid):
    await machine.start(sid)
    turn = await machine.begin_turn(sid)
    await machine.apply_risk(sid, turn, 10)


def test_pause_invalidates_approval_and_keeps_exit(guarded):
    async def exercise(m):
        await eligible(m, "CA1")
        assert await guard.operate(m.redis, "status") == "paused"
        with pytest.raises(guard.Paused):
            await m.issue_approval("CA1")
        await guard.operate(m.redis, "enable")
        old = await m.issue_approval("CA1")
        await guard.operate(m.redis, "pause")
        with pytest.raises(guard.Paused):
            await hooks.transfer_call(m, "CA1", old)
        await guard.operate(m.redis, "enable")
        with pytest.raises(ValueError):
            await hooks.transfer_call(m, "CA1", old)
        hooks.update_call.assert_not_called()
        await hooks.transfer_call(m, "CA1", await m.issue_approval("CA1"))
        hooks.update_call.assert_called_once()
        await guard.operate(m.redis, "pause")
        with pytest.raises(guard.Paused):
            await m.check_dial("CA1")
        await m.escalate("CA1")
        assert (await m.snapshot("CA1")).state == CallState.CONTAINMENT

    asyncio.run(exercise(guarded))


def test_concurrent_workers_share_limit(guarded):
    async def exercise(m):
        await guard.operate(m.redis, "enable")

        async def attempt(i):
            worker = CallStateMachine(m.redis)
            sid = f"CA{i}"
            await eligible(worker, sid)
            token = await worker.issue_approval(sid)
            try:
                await hooks.transfer_call(worker, sid, token)
            except guard.Paused:
                assert (await worker.snapshot(sid)).state == CallState.SCREENING
                assert not await worker.approve_transfer(sid, token, authenticated=True)
                return False
            return True

        assert sum(await asyncio.gather(*(attempt(i) for i in range(8)))) == 2
        assert hooks.update_call.call_count == 2
        await guard.operate(m.redis, "pause")
        await guard.operate(m.redis, "enable")
        assert not await attempt(9)
        await m.redis.zadd(guard.ATTEMPTS, {k: 0 for k in await m.redis.zrange(guard.ATTEMPTS, 0, -1)})
        assert await attempt(10)

    asyncio.run(exercise(guarded))


@pytest.mark.parametrize("error", [RedisUnavailable(), TimeoutError()])
def test_failure_denies_approval(guarded, monkeypatch, error):
    monkeypatch.setattr(guarded.redis, "get", AsyncMock(side_effect=error))
    with pytest.raises(guard.Paused):
        asyncio.run(guarded.issue_approval("CA1"))
    hooks.update_call.assert_not_called()
