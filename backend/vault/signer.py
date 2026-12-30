"""One household per isolated Unix socket. Never accept arbitrary signing bytes."""

import json
import logging
import os
import socket
import stat
from pathlib import Path

from . import crypto, key_admin
from .profile import Job

log = logging.getLogger(__name__)
LIMIT = 2_000_000


def receive(conn):
    with conn.makefile("rb") as stream:
        data = stream.readline(LIMIT + 1)
    if not data.endswith(b"\n") or len(data) > LIMIT:
        raise ValueError("Incomplete signing frame")
    return crypto.parse(data)


def send(conn, value):
    data = json.dumps(value, separators=(",", ":")).encode() + b"\n"
    if len(data) > LIMIT:
        raise ValueError("Oversized signing frame")
    conn.sendall(data)


def key_ids(trust):
    entries = key_admin.active(key_admin.validate(trust))
    if not entries:
        raise RuntimeError("Signing disabled")
    return {entry["algorithm"]: kid for kid, entry in entries.items()}


def sign_request(request, keys, owner, path):
    if set(request) != {"owner", "job"} or request["owner"] != owner or not owner:
        raise ValueError("Invalid signing request")
    job = Job.model_validate(request["job"]).check()
    if not os.getenv("VAULT_REGISTRY_SHA256"):
        raise RuntimeError("Missing signing registry pin")
    trust = crypto.trusted_registry(path.read_bytes())
    if set(key_ids(trust).values()) != set(crypto.registry(keys)):
        raise RuntimeError("Inactive signing material")
    return crypto.seal(job, keys, owner)["signatures"]


def remote(job, owner, trust):
    try:
        events, manifest = crypto.prepare(job, key_ids(trust), owner)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.connect(os.environ["VAULT_SIGNER_SOCKET"])
            send(conn, {"owner": owner, "job": job.model_dump()})
            signatures = receive(conn)
        bundle = dict(events=events, manifest=manifest, signatures=signatures)
        if not crypto.verify(bundle, trust, job.incident, owner)["verified"]:
            raise RuntimeError
        return bundle
    except Exception:
        # Worker must retry provider failures, never classify them as malformed jobs.
        raise RuntimeError("Evidence signer unavailable") from None


def serve():
    os.umask(0o077)
    path = Path(os.environ["VAULT_SIGNER_SOCKET"])
    owner = os.environ["VAULT_OWNER"]
    registry = Path("/trust/registry.json")
    keys = crypto.load_keys(Path("/keys"), Path("/run/keypass").read_bytes())
    if not owner.strip() or set(key_ids(crypto.trusted_registry(registry.read_bytes())).values()) != set(
        crypto.registry(keys)
    ):
        raise RuntimeError("Signing configuration unavailable")
    if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):
        path.unlink()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        path.chmod(0o660)
        server.listen(8)
        while True:
            conn, _ = server.accept()
            with conn:
                conn.settimeout(5)
                try:
                    send(conn, sign_request(receive(conn), keys, owner, registry))
                    log.info("event=vault_signed")
                except Exception:
                    log.warning("event=vault_signing_refused")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        serve()
    except Exception as exc:
        raise SystemExit("Signer unavailable: " + type(exc).__name__) from None
