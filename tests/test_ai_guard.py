import asyncio
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis

from backend.app import ai_guard as guard, transfer_guard, twilio_webhooks as hooks
from backend.app.classifier import Classification, POLICY_VERSION


@pytest.fixture
def redis(monkeypatch):
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.delenv("ANTHROPIC_BACKUP_CLASSIFIER_MODEL", raising=False)
    return FakeRedis()


def valid():
    return Classification(turn_id=1, policy_version=POLICY_VERSION, signals=[], uncertainty_note="")


async def check(redis, fn):
    return await guard.classify(redis, fn, 1, {1: "hello"})


def test_shared_outage_and_recovery(redis):
    async def run():
        await transfer_guard.operate(redis, "enable")
        previous = await transfer_guard.generation(redis)
        bad = AsyncMock(side_effect=TimeoutError)
        for _ in range(4):
            with pytest.raises(guard.Unavailable):
                await check(redis, bad)
        assert bad.await_count == 3
        assert await transfer_guard.operate(redis, "status") == "restricted-ai"
        with pytest.raises(transfer_guard.Paused):
            await transfer_guard.generation(redis)
        await redis.delete(guard.PROBE)
        with pytest.raises(guard.Unavailable):
            await check(redis, bad)
        assert await redis.exists(guard.OPEN)
        await redis.delete(guard.PROBE)
        ready = asyncio.Event()
        release = asyncio.Event()

        async def healthy(*args):
            ready.set()
            await release.wait()
            return valid()

        probe = asyncio.create_task(check(redis, healthy))
        await asyncio.wait_for(ready.wait(), 2)
        with pytest.raises(guard.Unavailable):
            await check(redis, bad)
        release.set()
        assert await probe == valid()
        assert not await redis.exists(guard.OPEN)
        with pytest.raises(transfer_guard.Paused):
            await transfer_guard.admit(redis, previous, reserve=True)
        assert previous != await transfer_guard.generation(redis)

    asyncio.run(run())


def test_bounded_backup(redis, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BACKUP_CLASSIFIER_MODEL", "backup")
    monkeypatch.setattr(guard, "PRIMARY_SECONDS", 0.01)

    async def provider(*args, model=None):
        if not model:
            await asyncio.sleep(3)
        assert model == "backup"
        return valid()

    assert asyncio.run(check(redis, provider)) == valid()


def test_invalid_result_and_notice_privacy(redis, monkeypatch, caplog):
    notify = AsyncMock()
    monkeypatch.setattr(hooks, "twilio_call", notify)

    async def run():
        invalid = valid().model_copy(update={"turn_id": 42})
        with pytest.raises(guard.Unavailable):
            await check(redis, AsyncMock(return_value=invalid))
        with pytest.raises(guard.Unavailable):
            await check(redis, AsyncMock(side_effect=RuntimeError("private example")))
        await asyncio.gather(*(guard.notify(redis) for _ in range(10)))
        notify.assert_awaited_once()
        assert "private example" not in caplog.text
        assert "private example" not in str(notify.await_args)

    asyncio.run(run())
