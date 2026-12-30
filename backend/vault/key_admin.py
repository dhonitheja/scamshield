"""Offline custody tool. Publish only registry.json and distribute its pin separately."""

import argparse
import os
from datetime import datetime, timezone
from pathlib import Path

import rfc8785

from . import crypto


def active(trust):
    return {kid: entry for kid, entry in trust.items() if entry["status"] == "trusted"}


def validate(trust):
    if not isinstance(trust, dict) or not trust:
        raise ValueError("Missing managed registry")
    groups = {}
    for kid, entry in trust.items():
        if entry["status"] not in ("trusted", "retired", "revoked"):
            raise ValueError("Unknown status")
        if crypto.digest(crypto.decode(entry["public"])) != kid:
            raise ValueError("Invalid key identifier")
        groups.setdefault(entry["pair"], []).append((kid, entry))
    for pair, members in groups.items():
        ids = {v["algorithm"]: k for k, v in members}
        if (
            len(members) != 2
            or set(ids) != set(crypto.ALGS)
            or ids["Ed25519"] != pair
            or len({v["status"] for _, v in members}) != 1
        ):
            raise ValueError("Inconsistent signing pair")
    if len(active(trust)) > 2:
        raise ValueError("Multiple active pairs")
    return trust


def update(action, output, *, previous=None, password=None, key_id=None):
    if action not in ("init", "rotate", "revoke") or (previous is None) != (action == "init"):
        raise ValueError("Invalid lifecycle transition")
    trust = {}
    if previous is not None:
        if not os.getenv("VAULT_REGISTRY_SHA256"):
            raise RuntimeError("Independent pin required")
        trust = validate(crypto.trusted_registry(previous.read_bytes()))
    if action == "revoke":
        if key_id not in trust or trust[key_id]["status"] == "revoked":
            raise ValueError("Unknown or already revoked key")
        for entry in trust.values():
            if entry["pair"] == trust[key_id]["pair"]:
                entry["status"] = "revoked"
    elif not password or len(password) < 32:
        raise ValueError("Provision a strong passphrase of at least 32 bytes")
    output.mkdir(mode=0o700, exist_ok=False)
    if action != "revoke":
        for entry in active(trust).values():
            entry["status"] = "retired"
        new = crypto.provision(output / "keys", password)
        pair = next(k for k, v in new.items() if v["algorithm"] == "Ed25519")
        for entry in new.values():
            entry["pair"] = pair
        trust.update(new)
    raw = rfc8785.dumps(validate(trust))
    path = output / "registry.json"
    with path.open("xb") as stream:
        stream.write(raw)
    pin = crypto.digest(raw)
    receipt = dict(
        action=action,
        at=datetime.now(timezone.utc).isoformat(),
        previous=os.environ.get("VAULT_REGISTRY_SHA256") if previous else None,
        registry=pin,
        active=sorted(active(trust)),
        revoked=key_id,
    )
    with (output / "receipt.json").open("xb") as stream:
        stream.write(rfc8785.dumps(receipt))
    return pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "rotate", "revoke"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--password-file", type=Path)
    parser.add_argument("--key-id")
    args = parser.parse_args()
    if (args.action == "revoke") != bool(args.key_id) or (args.action != "revoke") != bool(args.password_file):
        parser.error("Use a password file for init or rotate, and a key ID for revoke")
    os.umask(0o077)
    try:
        pin = update(
            args.action,
            args.output,
            previous=args.previous,
            key_id=args.key_id,
            password=args.password_file.read_bytes() if args.password_file else None,
        )
    except Exception as exc:
        raise SystemExit("Key operation refused: " + type(exc).__name__) from None
    print("Registry SHA-256", pin)


if __name__ == "__main__":
    main()
