"""Single voice process, bounded capture. No signing, DNS, disk or awaits on the call path."""

import asyncio
import hashlib
import logging
import os
import re
from urllib.parse import urlsplit
import time
import uuid
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field

from redis.asyncio import Redis
from redis.exceptions import RedisError

from .profile import ALLOWED_EXCERPTS, MAX_EVENTS, now

log = logging.getLogger(__name__)
QUEUE = "qev:v1:pending"
JOB_PREFIX = "qev:v1:job:"
PUSH = """if redis.call('EXISTS',KEYS[2]) == 1 then return 1 end
if redis.call('LLEN',KEYS[1]) >= 64 then return 0 end
redis.call('SET',KEYS[2],ARGV[2],'EX',ARGV[1])
redis.call('RPUSH',KEYS[1],KEYS[2])
redis.call('PERSIST',KEYS[1])
return 1"""
_active: "Recorder | None" = None


@dataclass
class Record:
    incident: str = field(default_factory=lambda: uuid.uuid4().hex)
    events: list = field(default_factory=list)
    expires: float = field(default_factory=lambda: time.monotonic() + 7200)
    risk: int = 0


def excerpt(value):
    return value if value in ALLOWED_EXCERPTS else None


class Recorder:
    def __init__(self):
        self.buffer: dict[bytes, Record] = {}
        self.pending: asyncio.Queue = asyncio.Queue(32)

    def add(self, sid, kind, data):
        key = hashlib.sha256(sid.encode()).digest()
        if kind == "start":
            # A busy delivery queue may never reach the idle cleanup timer.
            if len(self.buffer) >= 64:
                now_mono = time.monotonic()
                self.buffer = {k: v for k, v in self.buffer.items() if v.expires > now_mono}
            if key in self.buffer:
                return
            if len(self.buffer) >= 64:
                log.warning("event=vault_capacity")
                return
            self.buffer[key] = Record()
        rec = self.buffer.get(key)
        if not rec:
            return
        if len(rec.events) >= MAX_EVENTS or rec.expires <= time.monotonic():
            del self.buffer[key]
            log.warning("event=vault_incomplete")
            return
        if kind == "assessment":
            s = data["snapshot"]
            transcript = data.get("transcript") or {}
            data = dict(
                state=str(s.state),
                turn=s.turn_id,
                previous=rec.risk,
                risk=s.current_risk,
                peak=s.peak_risk,
                reasons=sorted(set(s.adjustments) & {"stir", "voip", "name_mismatch"}),
                kinship=s.kin_reply or "unknown",
                role=transcript.get("role"),
                excerpt=excerpt(transcript.get("text")),
                quotes=[
                    dict(category=q.category.value, turn=q.turn_id, excerpt=excerpt(q.quote))
                    for q in data.get("evidence") or []
                ],
            )
            rec.risk = s.current_risk
        rec.events.append(dict(seq=len(rec.events) + 1, at=now(), data=dict(kind=kind, **data)))
        if data.get("state") == "MESSAGE_CLOSED":
            del self.buffer[key]
            self.pending.put_nowait(dict(incident=rec.incident, count=len(rec.events), events=rec.events))

    async def drain(self, queue: Redis, ttl: int):
        from .profile import Job

        async with queue as client:
            while True:
                try:
                    item = await asyncio.wait_for(self.pending.get(), 30)
                except TimeoutError:
                    self.buffer = {k: v for k, v in self.buffer.items() if v.expires > time.monotonic()}
                    continue
                try:
                    body = Job.model_validate(item).check().model_dump_json()
                    job_key = JOB_PREFIX + uuid.uuid4().hex
                    for attempt in range(3):
                        try:
                            if await client.eval(PUSH, 2, QUEUE, job_key, ttl, body):  # type: ignore[misc]  # redis 7 shared sync/async stub
                                break
                            if attempt == 2:
                                log.warning("event=vault_queue_full")
                        except RedisError:
                            if attempt == 2:
                                raise
                        if attempt < 2:
                            await asyncio.sleep(0.1 * 2**attempt)
                except Exception:
                    log.warning("event=vault_delivery_failed")
                finally:
                    self.pending.task_done()


def record(sid, kind, **data):
    if _active is None:
        return
    try:
        _active.add(sid, kind, data)
    except Exception:
        if isinstance(sid, str):
            _active.buffer.pop(hashlib.sha256(sid.encode(errors="replace")).digest(), None)
        log.warning("event=vault_capture_failed")


def validate_queue(url):
    if os.getenv("SCAMSHIELD_ENV") != "production":
        return
    try:
        endpoint = urlsplit(url)
        if (
            endpoint.scheme != "rediss"
            or not endpoint.hostname
            or not endpoint.password
            or endpoint.port == 0
            or endpoint.netloc.endswith(":")
            or endpoint.query
            or endpoint.fragment
            or not re.fullmatch(r"(?:/[0-9]*)?", endpoint.path)
            or any(c.isspace() or ord(c) < 32 for c in url)
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise RuntimeError("Vault queue requires authenticated TLS") from None


@asynccontextmanager
async def lifespan():
    global _active
    url = os.getenv("VAULT_QUEUE_URL")
    if os.getenv("EVIDENCE_VAULT_ENABLED") != "1" or os.getenv("VAULT_CAPTURE_APPROVED") != "1":
        yield
        return
    if not url:
        raise RuntimeError("Approved vault capture requires a queue")
    validate_queue(url)
    try:
        hours = int(os.getenv("VAULT_RETENTION_HOURS", "24"))
        if not 1 <= hours <= 720:
            raise ValueError
        queue = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
    except (ValueError, TypeError):
        raise RuntimeError("Invalid vault queue or retention settings") from None
    recorder = Recorder()
    task = asyncio.create_task(recorder.drain(queue, hours * 3600))
    _active = recorder
    try:
        yield
    finally:
        _active = None
        with suppress(TimeoutError):
            await asyncio.wait_for(recorder.pending.join(), 2)
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task
