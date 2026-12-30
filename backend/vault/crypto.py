"""QEV v1. Offline verification accepts only a separately provisioned trust registry."""

import argparse
import base64
import hashlib
import os
import json
from pathlib import Path

import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

from .profile import Job

ALGS = {"Ed25519": ed25519.Ed25519PrivateKey, "ML-DSA-65": mldsa.MLDSA65PrivateKey}
PROFILE = {
    "purpose": "ScamShield/evidence/v1",
    "schema": 1,
    "hash": "SHA-256",
    "redaction": "controlled-phrases-v1",
    "policy": "scamshield-v2",
    "complete": True,
    "algorithms": list(ALGS),
}


def encode(value):
    return base64.b64encode(value).decode("ascii")


def decode(value):
    binary = base64.b64decode(value, validate=True)
    if encode(binary) != value:
        raise ValueError("noncanonical encoding")
    return binary


def digest(value):
    return hashlib.sha256(value).hexdigest()


def trusted_registry(raw):
    """Pin exact registry bytes independently of the registry mount."""
    pin = os.getenv("VAULT_REGISTRY_SHA256", "")
    if pin or os.getenv("SCAMSHIELD_ENV") == "production" or os.getenv("VAULT_SIGNER_SOCKET"):
        if digest(raw) != pin:
            raise RuntimeError("Untrusted vault registry")
    return parse(raw)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate fields")
    return result


def parse(blob):
    if len(blob) > 2_000_000:
        raise ValueError("oversized")
    return json.loads(blob, object_pairs_hook=unique)


def generate():
    return {alg: cls.generate() for alg, cls in ALGS.items()}


def registry(keys):
    result = {}
    for alg, key in keys.items():
        der = key.public_key().public_bytes(ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo)
        result[digest(der)] = dict(algorithm=alg, public=encode(der), status="trusted")
    return result


def provision(directory, password):
    keys = generate()
    directory.mkdir(mode=0o700, exist_ok=False)
    for alg, key in keys.items():
        blob = key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.BestAvailableEncryption(password))
        target = directory / alg
        with target.open("xb") as stream:
            stream.write(blob)
        target.chmod(0o600)
    return registry(keys)


def load_keys(directory, password):
    keys = {name: ser.load_pem_private_key((directory / name).read_bytes(), password) for name in ALGS}
    if any(not isinstance(keys[a], cls) for a, cls in ALGS.items()):
        raise ValueError("wrong signing key")
    return keys


def prepare(job, ids, owner):
    job.check()
    head = "0" * 64
    events = []
    for event in job.events:
        item = {**event.model_dump(), "previous": head, "incident": job.incident}
        head = digest(rfc8785.dumps(item))
        events.append(item)
    manifest = {
        **PROFILE,
        "owner": owner,
        "incident": job.incident,
        "count": job.count,
        "head": head,
        "closed": events[-1]["at"],
        "keys": ids,
    }
    return events, manifest


def seal(job, keys, owner):
    ids = {key["algorithm"]: kid for kid, key in registry(keys).items()}
    events, manifest = prepare(job, ids, owner)
    message = rfc8785.dumps(manifest)
    return dict(events=events, manifest=manifest, signatures={a: encode(keys[a].sign(message)) for a in ALGS})


def check_signature(alg, kid, trust, sig, message):
    try:
        entry = trust[kid]
        der = decode(entry["public"])
        if entry["status"] not in ("trusted", "retired") or entry["algorithm"] != alg or digest(der) != kid:
            return False
        key = ser.load_der_public_key(der)
        expected = ed25519.Ed25519PublicKey if alg == "Ed25519" else mldsa.MLDSA65PublicKey
        if not isinstance(key, expected):
            return False
        key.verify(decode(sig), message)
        return True
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return False


def verify(bundle, trust, incident, owner):
    report = {"verified": False, "chain": False, "signatures": dict.fromkeys(ALGS, False), "first_error": None}
    try:
        if set(bundle) != {"events", "manifest", "signatures"}:
            return report
        m = bundle["manifest"]
        events = bundle["events"]
        if not isinstance(events, list) or not 2 <= len(events) <= 256:
            return report
        message = rfc8785.dumps(m)
        for alg in ALGS:
            report["signatures"][alg] = check_signature(
                alg, m["keys"][alg], trust, bundle["signatures"].get(alg), message
            )
        if set(m["keys"]) != set(ALGS) or set(bundle["signatures"]) != set(ALGS):
            return report
        entries = [trust[kid] for kid in m["keys"].values()]
        if any("pair" in e or e.get("status") == "retired" for e in entries):
            if any(e["pair"] != m["keys"]["Ed25519"] for e in entries) or len({e["status"] for e in entries}) != 1:
                return report
        raw = []
        head = "0" * 64
        for index, event in enumerate(events, 1):
            if event["previous"] != head or event["incident"] != incident or event["seq"] != index:
                report["first_error"] = index
                return report
            raw.append({k: v for k, v in event.items() if k not in ("previous", "incident")})
            head = digest(rfc8785.dumps(event))
        Job.model_validate(dict(incident=incident, count=len(events), events=raw)).check()
        expected = {
            **PROFILE,
            "owner": owner,
            "incident": incident,
            "count": len(events),
            "head": head,
            "closed": events[-1]["at"],
            "keys": m["keys"],
        }
        report["chain"] = message == rfc8785.dumps(expected)
        report["verified"] = report["chain"] and all(report["signatures"].values())
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        pass
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("registry", type=Path)
    parser.add_argument("incident")
    parser.add_argument("owner")
    args = parser.parse_args()
    try:
        result = verify(
            parse(args.bundle.read_bytes()), trusted_registry(args.registry.read_bytes()), args.incident, args.owner
        )
    except (ValueError, OSError, RecursionError, RuntimeError):
        result = {"verified": False}
    print(json.dumps(result))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
