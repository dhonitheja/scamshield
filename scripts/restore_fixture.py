"""Only synthetic incidents on the disposable internal recovery network."""

import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

from fastapi import HTTPException

from backend.vault import api, crypto, profile, store, worker

checkpoint = Path(tempfile.gettempdir()) / "trust.json"
incident = profile.DEMO
owner = "staging"


def select(host, role):
    password = "local-fixture-only" if role == "postgres" else os.environ[role.upper() + "_PASSWORD"]
    os.environ["VAULT_DATABASE_URL"] = f"postgresql://{role}:{password}@{host}/postgres"


def seed(*, physical=False):
    passwords = {role + "_PASSWORD": secrets.token_hex(24) for role in ("WRITER", "READER", "RETENTION")}
    os.environ.update(passwords)
    for host in ("original",) if physical else ("original", "restored"):
        select(host, "postgres")
        store.initialize()
    select("original", "writer")
    keys = crypto.generate()
    trust = crypto.registry(keys)
    job = profile.Job(
        incident=incident,
        count=2,
        events=[
            profile.Event(seq=1, at=profile.now(), data=profile.Start(attestation="unknown")),
            profile.Event(
                seq=2,
                at=profile.now(),
                data=profile.Assessment(
                    state="MESSAGE_CLOSED", turn=1, previous=0, risk=0, peak=0, reasons=[], kinship="unknown", quotes=[]
                ),
            ),
        ],
    )
    worker.process(job.model_dump_json().encode(), keys, trust, owner, 24)
    select("original", "reader")
    body = api.read(incident, owner)
    assert crypto.verify(crypto.parse(body), trust, incident, owner)["verified"]
    fd = os.open(checkpoint, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump([passwords, trust, crypto.digest(body)], stream)


def verify():
    passwords, trust, digest = json.loads(checkpoint.read_text())
    os.environ.update(passwords)
    select("restored", "reader")
    body = api.read(incident, owner)
    assert crypto.digest(body) == digest
    result = crypto.verify(crypto.parse(body), trust, incident, owner)
    assert result["verified"] and all(result["signatures"].values())
    try:
        api.read(incident, "different-household")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Wrong owner could read incident")
    select("restored", "retention")
    assert store.purge() == 0
    select("restored", "postgres")
    with store.connect() as db:
        db.execute("UPDATE incidents SET expires=now()-interval '1 minute'")
    select("restored", "retention")
    assert store.purge() == 1
    checkpoint.unlink()
    print("PASS recovered 1/1, exact bytes, both signatures, owner isolation, expiry and purge")


if __name__ == "__main__":
    {"seed": seed, "physical": lambda: seed(physical=True), "verify": verify}[sys.argv[1]]()
