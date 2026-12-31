"""One worker per owner queue. Commit before acknowledgment, deduplicate after restart."""

import logging
import re
import os
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import redis
import rfc8785

from .capture import QUEUE, JOB_PREFIX, validate_queue
from .crypto import load_keys, parse, seal, verify, trusted_registry
from .profile import Job
from .store import connect
from . import signer

log = logging.getLogger(__name__)
REFERENCE = re.compile(re.escape(JOB_PREFIX.encode()) + rb"[0-9a-f]{32}")
ACK = """if redis.call('LINDEX',KEYS[1],0)==ARGV[1] then
    redis.call('LPOP',KEYS[1])
    if #KEYS == 2 then redis.call('DEL',KEYS[2]) end
end return 1"""


class InvalidJob(ValueError):
    """Only definitive input errors permit dropping an uncommitted queue entry."""


def process(raw, keys, trust, owner, hours):
    try:
        job = Job.model_validate(parse(raw)).check()
        # Reject numbers outside the canonical JSON range before signing.
        rfc8785.dumps(job.model_dump())
        closed = datetime.fromisoformat(job.events[-1].at)
        expires = closed + timedelta(hours=hours)
    except (ValueError, RecursionError, OverflowError):
        raise InvalidJob("invalid evidence input") from None
    now = datetime.now(timezone.utc)
    if expires <= now or closed > now + timedelta(minutes=1):
        raise InvalidJob("outside retention window")
    if keys is None:
        bundle = signer.remote(job, owner, trust)
    elif os.getenv("SCAMSHIELD_ENV") == "production" or any(e.get("pair") for e in trust.values()):
        raise RuntimeError("Managed signing requires an isolated signer")
    else:
        bundle = seal(job, keys, owner)
    if not verify(bundle, trust, job.incident, owner)["verified"]:
        raise RuntimeError("signing key unavailable")
    with connect() as db:
        if expires <= datetime.now(timezone.utc):
            raise InvalidJob("outside retention window")
        row = db.execute(
            """INSERT INTO incidents(owner,incident,expires,body) VALUES (%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING incident""",
            (owner, job.incident, expires, rfc8785.dumps(bundle)),
        ).fetchone()
        if not row:
            existing = db.execute(
                "SELECT body FROM incidents WHERE owner=%s AND incident=%s", (owner, job.incident)
            ).fetchone()
            try:
                prior = parse(bytes(existing[0])) if existing else None
            except (ValueError, RecursionError):
                raise RuntimeError("Unverified existing evidence") from None
            if not isinstance(prior, dict) or not verify(prior, trust, job.incident, owner)["verified"]:
                raise RuntimeError("Unverified existing evidence")
            if prior["events"] != bundle["events"]:
                raise InvalidJob("conflicting duplicate")


def run():
    if os.getenv("VAULT_SIGNER_SOCKET"):
        keys = None
    elif os.getenv("SCAMSHIELD_ENV") == "production":
        raise RuntimeError("Production requires an isolated signer")
    else:
        keys = load_keys(Path("/keys"), Path("/run/keypass").read_bytes())
    hours = int(os.environ["VAULT_RETENTION_HOURS"])
    if not 1 <= hours <= 720:
        raise ValueError("retention must be 1 to 720 hours")
    validate_queue(os.environ["VAULT_QUEUE_URL"])
    client = redis.Redis.from_url(os.environ["VAULT_QUEUE_URL"], socket_timeout=3)
    delay = 1
    migrated = False
    while True:
        try:
            # Remove the legacy one-hour list expiry, including after an upgrade
            # with pending jobs. Each incident has its own retention deadline.
            if not migrated:
                client.persist(QUEUE)
                migrated = True
            entry = client.lindex(QUEUE, 0)
            if entry is None:
                time.sleep(0.2)
                continue
            # Older producers queued JSON directly. New entries reference expiring payloads.
            referenced = REFERENCE.fullmatch(entry)
            raw = client.get(entry) if referenced else entry
            if raw is None:
                log.warning("event=vault_job_expired")
                client.eval(ACK, 1, QUEUE, entry)
                continue
            trust = trusted_registry(Path("/trust/registry.json").read_bytes())
            try:
                process(raw, keys, trust, os.environ["VAULT_OWNER"], hours)
            except InvalidJob:
                log.error("event=vault_invalid_or_expired")
            if referenced:
                client.eval(ACK, 2, QUEUE, entry, entry)
            else:
                client.eval(ACK, 1, QUEUE, entry)
            delay = 1
        except Exception as exc:
            log.error("event=vault_unavailable type=%s", type(exc).__name__)
            time.sleep(delay)
            delay = min(30, delay * 2)


if __name__ == "__main__":
    run()
