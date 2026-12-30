"""Synthetic data only. Executed in the isolated custody test project."""

import json
import os
import secrets
import sys
import time
from pathlib import Path

from fastapi import HTTPException

from backend.vault import api, crypto, key_admin, profile, store, worker

registry = Path("/trust/registry.json")
credentials = Path("/state/credentials")
owner = "synthetic"


def administer(action):
    os.umask(0o077)
    os.chown("/ipc", 10002, 10001)
    # The worker group needs traversal to reach sign.sock, but cannot list or modify this directory.
    # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
    os.chmod("/ipc", 0o710)
    os.chown("/state", 10001, 10001)
    temp = Path("/keys") / action
    secret = secrets.token_bytes(48)
    if action == "revoke":
        trust = crypto.trusted_registry(registry.read_bytes())
        kid = next(k for k, v in trust.items() if v["status"] == "retired")
        pin = key_admin.update(action, temp, previous=registry, key_id=kid)
    else:
        pin = key_admin.update(action, temp, previous=registry if action == "rotate" else None, password=secret)
        for alg in crypto.ALGS:
            path = Path("/keys") / alg
            (temp / "keys" / alg).replace(path)
            path.chmod(0o400)
            os.chown(path, 10002, 10001)
        password = Path("/secret/keypass")
        password.write_bytes(secret)
        password.chmod(0o400)
        os.chown(password, 10002, 10001)
    registry.write_bytes((temp / "registry.json").read_bytes())
    registry.chmod(0o444)
    print(pin)


def database(role):
    pwd = "local-fixture-only" if role == "postgres" else os.environ[role.upper() + "_PASSWORD"]
    os.environ["VAULT_DATABASE_URL"] = f"postgresql://{role}:{pwd}@original/postgres"


def check(action):
    assert os.access("/ipc", os.X_OK)
    assert not os.access("/ipc", os.R_OK) and not os.access("/ipc", os.W_OK)
    assert not Path("/keys").exists() and not Path("/run/keypass").exists()
    if action == "init":
        credentials.write_text(
            json.dumps({role + "_PASSWORD": secrets.token_hex(20) for role in ("WRITER", "READER", "RETENTION")})
        )
    os.environ.update(json.loads(credentials.read_text()))
    if action == "init":
        database("postgres")
        store.initialize()
    trust = crypto.trusted_registry(registry.read_bytes())
    if action != "revoke":
        for _ in range(50):
            if Path("/ipc/sign.sock").is_socket():
                break
            time.sleep(0.1)
        job = profile.Job(
            incident="a" * 32 if action == "init" else "b" * 32,
            count=2,
            events=[
                profile.Event(seq=1, at=profile.now(), data=profile.Start(attestation="unknown")),
                profile.Event(
                    seq=2,
                    at=profile.now(),
                    data=profile.Assessment(
                        state="MESSAGE_CLOSED",
                        turn=1,
                        previous=0,
                        risk=0,
                        peak=0,
                        reasons=[],
                        kinship="unknown",
                        quotes=[],
                    ),
                ),
            ],
        )
        database("writer")
        worker.process(job.model_dump_json(), None, trust, owner, 24)
    database("reader")
    for incident in ["a" * 32] if action == "init" else ["a" * 32, "b" * 32]:
        revoked = action == "revoke" and incident.startswith("a")
        try:
            assert api.export(incident, owner).status_code == 200
            assert not revoked
        except HTTPException as exc:
            assert revoked and exc.status_code == 409
    print("PASS custody", action)


if __name__ == "__main__":
    (administer if sys.argv[1] == "admin" else check)(sys.argv[2])
