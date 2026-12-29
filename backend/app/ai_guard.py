"""Shared classifier outage state. No transcript, call identifier or provider error stored."""

import asyncio
import logging
import os
import secrets

from redis.exceptions import WatchError

from .classifier import verify

log = logging.getLogger(__name__)
PREFIX = "scamshield:{transfers}:ai:"
OPEN = PREFIX + "open"
EPOCH = PREFIX + "epoch"
PROBE = PREFIX + "probe"
FAILURES = PREFIX + "failures"
NOTICE = PREFIX + "notice"
LIMIT = 3
WINDOW = 60
COOLDOWN = 30
PRIMARY_SECONDS = 6
BACKUP_SECONDS = 3


class Unavailable(RuntimeError):
    pass


def enabled():
    return os.getenv("SCAMSHIELD_ENV") == "production" or os.getenv("AI_GUARD") == "1"


async def notify(redis):
    # One attempt per five minutes across workers. No call data in the message.
    from . import twilio_webhooks as hooks

    try:
        if await redis.set(NOTICE, "1", nx=True, ex=300):
            async with asyncio.timeout(4):
                await hooks.twilio_call(
                    hooks.send_sms,
                    "ScamShield: AI screening is degraded. Do not rely on live warnings. Hang up if unsure and call back using a trusted number.",
                )
    except Exception as exc:
        log.error("event=ai_notice_failed error_class=%s", type(exc).__name__)


async def failed(redis):
    # Fixed window starting at the first failure. Only a single worker opens the circuit.
    for _ in range(8):
        async with redis.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(OPEN, FAILURES)
                if await pipe.exists(OPEN):
                    return
                count = int(await pipe.get(FAILURES) or 0) + 1
                pipe.multi()
                if count >= LIMIT:
                    pipe.set(OPEN, "1")
                    pipe.set(EPOCH, secrets.token_hex(16))
                    pipe.set(PROBE, "cooldown", ex=COOLDOWN)
                    pipe.delete(FAILURES)
                elif count == 1:
                    pipe.set(FAILURES, 1, ex=WINDOW)
                else:
                    pipe.incr(FAILURES)
                await pipe.execute()
                if count >= LIMIT:
                    log.error("event=ai_circuit_open")
                return
            except WatchError:
                await asyncio.sleep(0.005)
    raise Unavailable("Circuit state busy")


async def recover(redis, ticket):
    async with redis.pipeline(transaction=True) as pipe:
        await pipe.watch(PROBE, OPEN)
        value = await pipe.get(PROBE)
        if value not in (ticket, ticket.encode()) or not await pipe.exists(OPEN):
            raise Unavailable("Stale probe")
        pipe.multi()
        pipe.delete(PROBE, OPEN, FAILURES)
        await pipe.execute()
        log.info("event=ai_circuit_recovered")


async def classify(redis, provider, turn_id, turns):
    if not enabled():
        return verify(await provider(turn_id, turns), turn_id, turns)
    async with asyncio.timeout(10):
        ticket = None
        if await redis.exists(OPEN):
            ticket = secrets.token_hex(16)
            if not await redis.set(PROBE, ticket, nx=True, ex=COOLDOWN):
                raise Unavailable("Circuit open")
        backup = os.getenv("ANTHROPIC_BACKUP_CLASSIFIER_MODEL", "").strip()
        primary = os.getenv("ANTHROPIC_CLASSIFIER_MODEL") or os.getenv("ANTHROPIC_MODEL")
        for attempt in range(2 if backup and backup != primary else 1):
            try:
                async with asyncio.timeout(BACKUP_SECONDS if attempt else PRIMARY_SECONDS):
                    options = {"model": backup} if attempt else {}
                    report = await provider(turn_id, turns, **options)
                    result = verify(report, turn_id, turns)
                    if len(result.signals) != len(report.signals):
                        raise ValueError("Unverified classification")
            except Exception as exc:
                log.warning("event=ai_attempt_failed attempt=%d error_class=%s", attempt + 1, type(exc).__name__)
                continue
            if ticket:
                await recover(redis, ticket)
            if attempt:
                log.warning("event=ai_backup_used")
            return result
        if not ticket:
            await failed(redis)
        raise Unavailable("No verified assessment")
