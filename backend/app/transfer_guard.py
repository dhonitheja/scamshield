"""Operator-controlled transfer admission. Never gate containment, alerts or hangup."""

import argparse
import hashlib
import asyncio
import logging
import os
import re
import secrets

from redis.exceptions import RedisError, WatchError

from . import ai_guard

log = logging.getLogger(__name__)
PERMIT = "scamshield:{transfers}:permit"
ATTEMPTS = "scamshield:{transfers}:attempts"
SLOTS = "scamshield:{transfers}:slots"
SPEND = "scamshield:{transfers}:reserved"
COACH_LOSS = "scamshield:{transfers}:coach-loss"


def controls():
    values = []
    for key, default in (
        ("MAX_ACTIVE_TRANSFERS", "5"),
        ("TRANSFER_BUDGET_CENTS", "0"),
        ("TRANSFER_RESERVE_CENTS", "0"),
    ):
        value = os.getenv(key, default)
        if not re.fullmatch(r"0|[1-9][0-9]{0,7}", value):
            raise RuntimeError(f"Configure {key} as an unsigned integer")
        values.append(int(value))
    slots, budget, reserve = values
    if slots < 1 or bool(budget) != bool(reserve) or reserve > budget:
        raise RuntimeError("Invalid transfer capacity or budget")
    if os.getenv("REQUIRE_TRANSFER_BUDGET") == "1" and not budget:
        raise RuntimeError("A transfer budget and per-transfer reserve are required")
    return slots, budget, reserve


def member(sid):
    return hashlib.sha256(sid.encode()).hexdigest()


async def release(redis, sid):
    if enforced():
        await redis.zrem(SLOTS, member(sid))


async def overview(redis):
    slots, budget, reserve = controls()
    now = int((await redis.time())[0])
    used = int(await redis.get(SPEND) or 0)
    return {
        "control": await operate(redis, "status") if enforced() else "development",
        "active": await redis.zcount(SLOTS, now + 1, "+inf"),
        "capacity": slots,
        "reserved": used,
        "budget": budget,
        "reserve": reserve,
        "coach_loss": bool(await redis.exists(COACH_LOSS)),
        "ai_restricted": bool(await redis.exists(ai_guard.OPEN)),
    }


class Paused(ValueError):
    """No permission to initiate a new transfer."""


def enforced():
    return os.getenv("SCAMSHIELD_ENV") == "production" or os.getenv("TRANSFER_GUARD") == "1"


def limit():
    value = os.getenv("TRANSFER_LIMIT_PER_MINUTE", "5")
    if not re.fullmatch("[1-9][0-9]{0,3}", value):
        raise RuntimeError("Configure TRANSFER_LIMIT_PER_MINUTE between 1 and 9999")
    return int(value)


def deny(reason):
    log.warning("event=transfer_blocked reason=%s", reason)
    raise Paused("Transfers unavailable")


def parse(raw):
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="replace")
    if not isinstance(raw, str) or not re.fullmatch("[0-9a-f]{32}", raw):
        deny("paused")
    return raw


async def primary_prefix(redis):
    if os.getenv("REQUIRE_MANAGED_STATE") != "1":
        return ""
    info = await redis.info("replication")
    epoch = str(info.get("master_replid", ""))
    if info.get("role") != "master" or not re.fullmatch("[a-f0-9]{40}", epoch) or epoch == "0" * 40:
        raise RedisError("Writable Redis primary required")
    return epoch + ":"


async def check_primary(client):
    try:
        await primary_prefix(client)
    except (RedisError, asyncio.CancelledError):
        # Re-resolve the writer endpoint without interrupting unrelated requests.
        await client.connection_pool.disconnect(inuse_connections=False)
        raise


def active_permit(raw, prefix):
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="replace")
    if not raw or not raw.startswith(prefix):
        return None
    return parse(raw[len(prefix) :])


async def current(redis):
    permit = active_permit(await redis.get(PERMIT), await primary_prefix(redis))
    if not permit:
        deny("paused")
    if ai_guard.enabled():
        blocked, epoch = await redis.mget(ai_guard.OPEN, ai_guard.EPOCH)
        if blocked is not None:
            deny("ai_unavailable")
        if epoch is not None:
            return permit + ":" + parse(epoch)
    return permit


async def generation(redis):
    if not enforced():
        return ""
    try:
        async with asyncio.timeout(1):
            return await current(redis)
    except (RedisError, TimeoutError):
        deny("state_unavailable")


async def admit(redis, expected, *, reserve=False, sid=None):
    if not enforced():
        return
    if not reserve:
        if await generation(redis) != expected:
            deny("stale_approval")
        return
    # Redis time and WATCH keep the rolling budget consistent across workers.
    try:
        async with asyncio.timeout(1):
            for _ in range(8):
                try:
                    async with redis.pipeline(transaction=True) as pipe:
                        await pipe.watch(PERMIT, ATTEMPTS, ai_guard.OPEN, ai_guard.EPOCH, SLOTS, SPEND)
                        if await current(pipe) != expected:
                            deny("stale_approval")
                        seconds, micros = await pipe.time()
                        if not sid:
                            deny("missing_call")
                        slots, budget, cost = controls()
                        if await pipe.zcount(SLOTS, seconds + 1, "+inf") >= slots:
                            deny("capacity")
                        if budget and int(await pipe.get(SPEND) or 0) + cost > budget:
                            deny("budget")
                        now = seconds * 1000000 + micros
                        cutoff = now - 60000000
                        if await pipe.zcount(ATTEMPTS, cutoff + 1, "+inf") >= limit():
                            deny("attempt_limit")
                        pipe.multi()
                        pipe.zremrangebyscore(SLOTS, "-inf", seconds)
                        pipe.zadd(SLOTS, {member(sid): seconds + 3900})
                        pipe.expire(SLOTS, 4000)
                        if budget:
                            pipe.incrby(SPEND, cost)
                            pipe.expireat(SPEND, (seconds // 86400 + 1) * 86400)
                        pipe.zremrangebyscore(ATTEMPTS, "-inf", cutoff)
                        pipe.zadd(ATTEMPTS, {secrets.token_hex(16): now})
                        pipe.expire(ATTEMPTS, 65)
                        await pipe.execute()
                        if os.getenv("REQUIRE_MANAGED_STATE") == "1" and await current(redis) != expected:
                            deny("stale_approval")
                        return
                except WatchError:
                    await asyncio.sleep(0.005)
    except (RedisError, TimeoutError):
        deny("state_unavailable")
    deny("contention")


async def operate(redis, action):
    if not enforced():
        raise RuntimeError("Guard disabled in development")
    if action == "pause":
        await redis.delete(PERMIT)
    elif action == "enable":
        await redis.set(PERMIT, await primary_prefix(redis) + secrets.token_hex(16), nx=True)
    elif action != "status":
        raise ValueError("Unknown command")
    raw, blocked = await redis.mget(PERMIT, ai_guard.OPEN)
    state = "enabled" if active_permit(raw, await primary_prefix(redis)) else "paused"
    if state == "enabled" and blocked is not None and ai_guard.enabled():
        state = "restricted-ai"
    if action != "status":
        log.warning("event=transfer_control action=%s state=%s", action, state)
    return state


async def main(action):
    from .state_machine import connect

    client = connect()
    try:
        async with asyncio.timeout(3):
            print(await operate(client, action))
    except (RedisError, TimeoutError, Paused, RuntimeError):
        raise SystemExit("Transfer control unavailable. Verify state before proceeding.") from None
    finally:
        await client.aclose()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["pause", "status", "enable"])
    asyncio.run(main(cli.parse_args().action))
