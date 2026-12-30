"""Isolated TLS Redis promotion using real replication and a simulated writer DNS change."""

import asyncio
import os
import socket
from contextlib import AsyncExitStack
from unittest.mock import patch

from redis.exceptions import RedisError

from backend.app import state_machine, transfer_guard as guard


async def run():
    assert os.environ["REDIS_URL"] == "rediss://default:fixture@test-state:6379/0"
    async with AsyncExitStack() as stack:
        workers = [await stack.enter_async_context(state_machine.connect()) for _ in range(2)]
        old = await stack.enter_async_context(state_machine.connect())
        os.environ["REDIS_URL"] = os.environ["REDIS_URL"].replace("test-state", "standby")
        new = await stack.enter_async_context(state_machine.connect())
        os.environ["REDIS_URL"] = os.environ["REDIS_URL"].replace("standby", "test-state")
        for _ in range(100):
            if (await new.info("replication"))["master_link_status"] == "up":
                break
            await asyncio.sleep(0.2)
        else:
            raise AssertionError("Replica did not synchronize")
        assert await guard.operate(old, "enable") == "enabled"
        permit = await guard.generation(workers[0])
        assert await guard.generation(workers[1]) == permit
        await guard.admit(old, permit, reserve=True, sid="synthetic")
        assert await old.wait(1, 5000) == 1
        assert await new.get(guard.PERMIT) == await old.get(guard.PERMIT)
        assert int(await new.get(guard.SPEND)) == 50
        await new.execute_command("REPLICAOF", "NO", "ONE")
        await old.execute_command("REPLICAOF", "standby", 6379)
        resolve = socket.getaddrinfo

        def switched(host, *args, **kwargs):
            return resolve("standby" if host == "test-state" else host, *args, **kwargs)

        with patch.object(socket, "getaddrinfo", switched):
            for worker in workers:
                try:
                    await guard.check_primary(worker)
                except RedisError:
                    pass
                else:
                    raise AssertionError("Demoted connection reported ready")
                await guard.check_primary(worker)
                assert await guard.operate(worker, "status") == "paused"
                try:
                    await guard.admit(worker, permit, reserve=True, sid="stale")
                except guard.Paused:
                    pass
                else:
                    raise AssertionError("Replicated permit was accepted")
            assert int(await new.get(guard.SPEND)) == 50
            assert await guard.operate(new, "pause") == "paused"
            assert await guard.operate(new, "enable") == "enabled"
            assert await guard.generation(workers[0]) != permit
            assert await guard.operate(new, "pause") == "paused"
            assert await guard.operate(workers[1], "status") == "paused"
        print("PASS TLS promotion, two worker pools reconnected, stale permit denied, budget preserved, paused")


if __name__ == "__main__":
    asyncio.run(run())
