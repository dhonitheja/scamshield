"""Independent, single-writer service monitor and durable webhook outbox."""

import argparse
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import httpx

FLAGS = {"capacity", "budget", "coach_loss", "ai_restricted"}
EVENTS = FLAGS | {"backend", "state", "dashboard", "access", "probe", "deployment", "rollback", "test"}


def endpoint(name, *, webhook=False):
    value = os.environ[name]
    url = urlsplit(value)
    local = url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
    if (
        not url.hostname
        or url.username is not None
        or url.fragment
        or url.query
        or (url.scheme != "https" and not local)
        or (not webhook and url.path)
    ):
        raise ValueError("Use HTTPS or loopback HTTP without embedded credentials")
    return value


def database():
    root = Path(os.environ.get("OPS_DIRECTORY", ".scamshield-ops"))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(root / "operations.sqlite", timeout=5)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS signals(name TEXT PRIMARY KEY, active INTEGER, streak INTEGER, seen INTEGER);
        CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, name TEXT, phase TEXT, created INTEGER,
                                         tries INTEGER DEFAULT 0, due INTEGER DEFAULT 0);
    """)
    return db


def enqueue(db, name, phase, now):
    if name not in EVENTS or phase not in ("firing", "resolved", "restored", "failed", "test"):
        raise ValueError("Unknown operational signal")
    db.execute("INSERT INTO outbox(id,name,phase,created) VALUES(?,?,?,?)", (secrets.token_hex(16), name, phase, now))


def record(db, readings, now):
    with db:
        if readings.get("probe"):
            # Missing observations break a streak without clearing active alarms.
            db.executemany("UPDATE signals SET streak=0 WHERE name=?", [(name,) for name in FLAGS])
        for name, bad in readings.items():
            row = db.execute("SELECT active,streak FROM signals WHERE name=?", (name,)).fetchone()
            active, streak = row or (0, 0)
            streak = 0 if active == bad else streak + 1
            threshold = 1 if bad and name in {"coach_loss", "access", "budget", "ai_restricted"} else 2
            if streak >= threshold:
                active, streak = int(bad), 0
                enqueue(db, name, "firing" if active else "resolved", now)
            db.execute("INSERT OR REPLACE INTO signals VALUES(?,?,?,?)", (name, active, streak, now))


def deliver(db, client, now):
    url = endpoint("OPS_WEBHOOK_URL", webhook=True)
    token = os.environ["OPS_WEBHOOK_TOKEN"]
    if len(token.strip()) < 24 or token == os.environ["OPERATIONS_PROBE_TOKEN"]:
        raise ValueError("Use a dedicated webhook token")
    # Deployment and rollback describe one incident. Keep their receipts in order.
    rows = db.execute(
        """SELECT id,name,phase,created,tries FROM outbox WHERE due<=?
                         AND rowid IN (SELECT min(rowid) FROM outbox
                         GROUP BY CASE WHEN name='rollback' THEN 'deployment' ELSE name END)""",
        (now,),
    ).fetchall()
    for key, name, phase, created, tries in rows:
        try:
            with client.stream(
                "POST",
                url,
                follow_redirects=False,
                headers={"Authorization": "Bearer " + token, "Idempotency-Key": key},
                json={"service": "scamshield", "event": name, "state": phase, "timestamp": created, "id": key},
            ) as response:
                sent = 200 <= response.status_code < 300
        except httpx.HTTPError:
            sent = False
        with db:
            if sent:
                db.execute("DELETE FROM outbox WHERE id=?", (key,))
            else:
                db.execute(
                    "UPDATE outbox SET tries=tries+1,due=? WHERE id=?", (now + min(300, 5 * 2 ** min(tries, 6)), key)
                )
                print("event=alert_delivery_failed", flush=True)
    return db.execute("SELECT count(*) FROM outbox").fetchone()[0]


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate probe field")
    return fields


def probe(client):
    backend, dashboard = endpoint("OPS_BACKEND"), endpoint("OPS_DASHBOARD")
    result = {}
    for name, url, expected in (
        ("backend", backend + "/healthz", 200),
        ("state", backend + "/readyz", 200),
        ("dashboard", dashboard + "/", 200),
        ("access", dashboard + "/api/operations", 401),
    ):
        try:
            with client.stream("GET", url, follow_redirects=False) as response:
                result[name] = response.status_code != expected
        except httpx.HTTPError:
            result[name] = True
    try:
        with client.stream(
            "GET",
            backend + "/internal/operations",
            headers={"Authorization": "Bearer " + os.environ["OPERATIONS_PROBE_TOKEN"], "Accept-Encoding": "identity"},
            follow_redirects=False,
        ) as reply:
            if reply.status_code != 200 or reply.headers.get("content-encoding", "identity") != "identity":
                raise ValueError
            body = bytearray()
            for chunk in reply.iter_bytes():
                if len(body) + len(chunk) > 4096:
                    raise ValueError
                body.extend(chunk)
            data = json.loads(body, object_pairs_hook=unique_fields)
        if (
            not isinstance(data, dict)
            or set(data) != FLAGS | {"paused", "drained"}
            or not all(type(data.get(k)) is bool for k in FLAGS | {"paused", "drained"})
        ):
            raise ValueError
        result.update({k: data[k] for k in FLAGS})
        result["probe"] = False
        return result, data["paused"] and data["drained"]
    except (ValueError, RecursionError, httpx.HTTPError):
        result["probe"] = True
        return result, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["monitor", "once", "test"])
    args = parser.parse_args()
    with closing(database()) as db, httpx.Client(trust_env=False, follow_redirects=False, timeout=3) as client:
        if args.action == "test":
            with db:
                enqueue(db, "test", "test", int(time.time()))
            return int(bool(deliver(db, client, int(time.time()))))
        while True:
            readings, _ = probe(client)
            now = int(time.time())
            record(db, readings, now)
            pending = deliver(db, client, now)
            print(json.dumps({"time": now, "alarms": readings, "pending": pending}), flush=True)
            if args.action == "once":
                return int(bool(pending) or any(readings.values()))
            time.sleep(10)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit("Monitor unavailable: " + type(exc).__name__) from None
