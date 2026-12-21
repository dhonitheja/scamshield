"""Measure local sealing and verification. Independently check the exported manifest with OpenSSL 3.5+."""

import argparse
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import platform

import rfc8785
from backend.vault.crypto import parse, seal, verify, generate, registry, decode
from backend.vault.profile import Job, DEMO

LIMIT_MS = {"seal": 20, "verify": 10}


def report_latency(size, label, values):
    # Nearest rank, using unrounded milliseconds for the release decision.
    p95 = sorted(values)[(95 * len(values) - 1) // 100]
    limit = LIMIT_MS[label]
    passed = p95 <= limit
    print(
        f"{size} events {label} n={len(values)} p50={statistics.median(values):.3f} ms "
        f"p95={p95:.3f} ms target<={limit} ms {'PASS' if passed else 'FAIL'}"
    )
    return passed


def check_openssl(bundle, trust):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        message = path / "manifest"
        message.write_bytes(rfc8785.dumps(bundle["manifest"]))
        for alg, kid in bundle["manifest"]["keys"].items():
            key = path / "key"
            key.write_bytes(decode(trust[kid]["public"]))
            sig = path / "sig"
            sig.write_bytes(decode(bundle["signatures"][alg]))
            subprocess.run(
                [
                    "openssl",
                    "pkeyutl",
                    "-verify",
                    "-rawin",
                    "-pubin",
                    "-keyform",
                    "DER",
                    "-inkey",
                    str(key),
                    "-sigfile",
                    str(sig),
                    "-in",
                    str(message),
                ],
                check=True,
            )
            print(alg, "independent signature verification passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("registry", type=Path)
    parser.add_argument("--openssl", action="store_true")
    parser.add_argument("--check", action="store_true", help="Exit 1 if any p95 latency exceeds its target")
    args = parser.parse_args()
    data = args.bundle.read_bytes()
    bundle = parse(data)
    trust = parse(args.registry.read_bytes())
    if not verify(bundle, trust, DEMO, "lab")["verified"]:
        raise ValueError("invalid demo")
    if args.openssl:
        check_openssl(bundle, trust)
    raw = [{k: v for k, v in event.items() if k not in ("previous", "incident")} for event in bundle["events"]]
    job = Job.model_validate(dict(events=raw, count=len(raw), incident=DEMO))
    keys = generate()
    trust = registry(keys)
    print(
        platform.platform(),
        platform.python_version(),
        os.cpu_count(),
        "logical CPUs",
        len(raw),
        "events",
        len(data),
        "bytes",
    )
    passed = True
    for size in dict.fromkeys([len(raw), 64]):
        events = [raw[0]] + [dict(raw[1], seq=i) for i in range(2, size)] + [dict(raw[-1], seq=size)]
        sample = job if size == len(raw) else Job.model_validate(dict(events=events, count=size, incident=DEMO))
        signing = []
        checking = []
        for i in range(210):
            a = time.perf_counter_ns()
            result = seal(sample, keys, "lab")
            b = time.perf_counter_ns()
            report = verify(result, trust, DEMO, "lab")
            c = time.perf_counter_ns()
            if not report["verified"]:
                raise ValueError("verification failed")
            if i >= 10:
                signing.append((b - a) / 1e6)
                checking.append((c - b) / 1e6)
        for label, values in [("seal", signing), ("verify", checking)]:
            if not report_latency(size, label, values):
                passed = False
    if args.check and not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
