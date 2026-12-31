"""Guarded, single-host Docker Compose image-pair release for a drained deployment."""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

import httpx

from scripts import operations as ops

SERVICES = ("backend", "dashboard")
PORTS = {"backend": 8000, "dashboard": 3000}
ID = re.compile(r"sha256:[0-9a-f]{64}")


def command(*args, overlay=None):
    process = subprocess.run(
        ["docker", *args],
        input=overlay or "",
        capture_output=True,
        text=True,
        timeout=180,
        env={**os.environ, "COMPOSE_DISABLE_ENV_FILE": "1"},
    )
    if process.returncode:
        raise RuntimeError("Container command failed")
    return process.stdout.strip()


class Stack:
    def __init__(self, project, files):
        self.args = ["compose", "-p", project]
        for path in files:
            self.args.extend(["-f", path])

    def compose(self, *args):
        return command(*self.args, *args)

    def container(self, service):
        container = self.compose("ps", "-q", service)
        if not re.fullmatch("[0-9a-f]{12,64}", container):
            raise RuntimeError("Expected one running container per service")
        return container

    def pair(self):
        images = {}
        for service in SERVICES:
            container = self.container(service)
            images[service] = command("inspect", "--format", "{{.Image}}", container)
        return images

    def preflight(self):
        # Never log resolved Compose output. Skip loading the services' secret files.
        services = json.loads(self.compose("config", "--no-env-resolution", "--format", "json"))["services"]
        for name, target in PORTS.items():
            spec = services[name]
            ports = spec.get("ports", [])
            if (
                spec.get("network_mode")
                or len(ports) != 1
                or ports[0].get("host_ip") != "127.0.0.1"
                or ports[0].get("target") != target
                or ports[0].get("protocol", "tcp") != "tcp"
            ):
                raise RuntimeError("Unsafe release network configuration")

    def ports(self):
        origins = {}
        for service, port in PORTS.items():
            mappings = json.loads(
                command("inspect", "--format", "{{json .NetworkSettings.Ports}}", self.container(service))
            )
            published = {k: v for k, v in mappings.items() if v}
            bindings = published.get(f"{port}/tcp", [])
            if len(published) != 1 or len(bindings) != 1 or bindings[0].get("HostIp") != "127.0.0.1":
                raise RuntimeError("Expected private loopback binding")
            host_port = bindings[0].get("HostPort", "")
            if not re.fullmatch("[1-9][0-9]{0,4}", host_port) or int(host_port) > 65535:
                raise RuntimeError("Invalid release port")
            origins["OPS_" + service.upper()] = "http://127.0.0.1:" + host_port
        os.environ.update(origins)

    def apply(self, images):
        self.preflight()
        overlay = json.dumps({"services": {k: {"image": v} for k, v in images.items()}})
        command(
            *self.args,
            "-f",
            "-",
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--no-deps",
            "--force-recreate",
            "--wait",
            "--wait-timeout",
            "90",
            *SERVICES,
            overlay=overlay,
        )

    def check(self, images, client, samples):
        if self.pair() != images:
            raise RuntimeError("Unexpected release")
        for i in range(samples):
            if i:
                time.sleep(3)
            self.ports()
            signals, safe = ops.probe(client)
            if not safe or any(signals.values()):
                raise RuntimeError("Release gate failed")
        if self.pair() != images:
            raise RuntimeError("Release changed during observation")


def validate(images):
    if set(images) != set(SERVICES):
        raise ValueError("Incomplete release")
    for image in images.values():
        if not ID.fullmatch(image) or command("image", "inspect", "--format", "{{.Id}}", image) != image:
            raise ValueError("Preload the exact immutable image IDs")


def rollout(db, stack, client, project, candidate, samples=6):
    stack.preflight()
    db.execute("CREATE TABLE IF NOT EXISTS releases(project TEXT PRIMARY KEY, previous TEXT)")
    row = db.execute("SELECT previous FROM releases WHERE project=?", (project,)).fetchone()
    if candidate is None:
        if not row:
            raise RuntimeError("No interrupted release")
        previous = json.loads(row[0])
        validate(previous)
    else:
        if row:
            raise RuntimeError("Recover interrupted release first")
        previous = stack.pair()
        validate(previous)
        validate(candidate)
        if previous == candidate:
            raise ValueError("No change")
        stack.check(previous, client, 1)
        with db:
            db.execute("INSERT INTO releases VALUES (?,?)", (project, json.dumps(previous)))
        try:
            stack.apply(candidate)
            stack.check(candidate, client, samples)
        except (Exception, KeyboardInterrupt):
            try:
                with db:
                    ops.enqueue(db, "deployment", "failed", int(time.time()))
            except sqlite3.Error:
                # The journal already exists. A full outbox must not block restoration.
                print("event=deployment_alert_unavailable", flush=True)
        else:
            with db:
                db.execute("DELETE FROM releases WHERE project=?", (project,))
            return "accepted"
    try:
        stack.apply(previous)
        stack.check(previous, client, 2)
    except (Exception, KeyboardInterrupt):
        with db:
            ops.enqueue(db, "rollback", "failed", int(time.time()))
        raise RuntimeError("Rollback not verified, keep ingress closed") from None
    with db:
        ops.enqueue(db, "rollback", "restored", int(time.time()))
        db.execute("DELETE FROM releases WHERE project=?", (project,))
    return "restored"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["deploy", "recover"])
    parser.add_argument("--project", required=True)
    parser.add_argument("-f", action="append", required=True)
    parser.add_argument("--ingress-closed-and-drained", action="store_true", required=True)
    for name in SERVICES:
        parser.add_argument("--" + name)
    args = parser.parse_args()
    pair = {name: getattr(args, name) for name in SERVICES} if args.action == "deploy" else None
    with closing(ops.database()) as db, httpx.Client(trust_env=False, timeout=3) as client:
        lock = Path(os.environ.get("OPS_DIRECTORY", ".scamshield-ops")) / "release-lock.sqlite"
        with closing(sqlite3.connect(lock, timeout=0)) as exclusive:
            exclusive.execute("BEGIN IMMEDIATE")
            outcome = rollout(db, Stack(args.project, args.f), client, args.project, pair)
            print(outcome)
            return int(outcome != "accepted" and args.action == "deploy")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit("Release stopped. Keep ingress closed. " + type(exc).__name__) from None
