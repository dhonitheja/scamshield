import json
import secrets
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main, transfer_guard
from scripts import operations as ops, release


def test_monitor_command_to_authenticated_loopback_receiver(environment, monkeypatch):
    receiver_token = secrets.token_urlsafe(32)
    messages = []

    class Pair(BaseHTTPRequestHandler):
        loss = True

        def log_message(self, *args):
            pass

        def do_GET(self):
            status, body = 200, {}
            if self.path == "/internal/operations":
                if self.headers.get("Authorization") != "Bearer " + environment:
                    status = 404
                else:
                    body = dict(
                        paused=True,
                        drained=True,
                        budget=False,
                        capacity=False,
                        ai_restricted=False,
                        coach_loss=self.loss,
                    )
            elif self.path == "/api/operations":
                status = 401
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_POST(self):
            if self.path != "/alerts" or self.headers.get("Authorization") != "Bearer " + receiver_token:
                self.send_error(401)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages.append((body["event"], body["state"]))
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Pair) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            monkeypatch.setenv("OPS_BACKEND", origin)
            monkeypatch.setenv("OPS_DASHBOARD", origin)
            monkeypatch.setenv("OPS_WEBHOOK_URL", origin + "/alerts")
            monkeypatch.setenv("OPS_WEBHOOK_TOKEN", receiver_token)
            monkeypatch.setattr(sys, "argv", ["operations", "once"])
            assert ops.main() == 1
            assert ops.main() == 1
            Pair.loss = False
            assert ops.main() == 0
            assert ops.main() == 0
            assert messages == [("coach_loss", "firing"), ("coach_loss", "resolved")]
        finally:
            server.shutdown()
            thread.join()


def test_alerts_are_immediate_and_redirects_do_not_receive_secrets(environment, monkeypatch):
    monkeypatch.setenv("OPS_WEBHOOK_URL", "https://alerts.example.org/events")
    calls = []

    def redirect(request):
        calls.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://other.example.org"})

    with closing(ops.database()) as db, httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        ops.record(db, {"coach_loss": True, "budget": True, "capacity": True}, 100)
        assert ops.deliver(db, client, 100) == 2
        assert calls == ["alerts.example.org"] * 2
        monkeypatch.setenv("OPS_WEBHOOK_URL", "http://alerts.example.org")
        with pytest.raises(ValueError):
            ops.deliver(db, client, 110)


def test_release_refuses_unpaused_or_busy_target(monkeypatch):
    stack = release.Stack("fixture", [])
    images = {"backend": "current", "dashboard": "current"}
    monkeypatch.setattr(stack, "pair", lambda: images)
    monkeypatch.setattr(stack, "ports", lambda: None)
    monkeypatch.setattr(ops, "probe", lambda _: ({"backend": False}, False))
    with pytest.raises(RuntimeError, match="gate"):
        stack.check(images, None, 1)


def test_no_default_probe_secret(monkeypatch):
    monkeypatch.delenv("OPERATIONS_PROBE_TOKEN", raising=False)
    with TestClient(main.app) as client:
        assert client.get("/internal/operations", headers={"Authorization": "Bearer "}).status_code == 404


@pytest.fixture
def environment(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("OPS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("OPERATIONS_PROBE_TOKEN", token)
    monkeypatch.setenv("OPS_WEBHOOK_TOKEN", secrets.token_urlsafe(32))
    monkeypatch.setenv("OPS_BACKEND", "http://127.0.0.1:8000")
    monkeypatch.setenv("OPS_DASHBOARD", "http://127.0.0.1:3000")
    return token


def test_private_flags(environment, monkeypatch):
    result = dict(
        active=0,
        capacity=3,
        control="paused",
        budget=100,
        reserved=90,
        reserve=20,
        ai_restricted=False,
        coach_loss=True,
        private="do-not-send",
    )
    overview = AsyncMock(return_value=result)
    monkeypatch.setattr(transfer_guard, "overview", overview)
    with TestClient(main.app) as client:
        assert client.get("/internal/operations").status_code == 404
        overview.assert_not_called()
        headers = {"Authorization": "Bearer " + environment}
        reply = client.get("/internal/operations", headers=headers)
        assert reply.json() == dict(
            paused=True, drained=True, capacity=False, budget=True, coach_loss=True, ai_restricted=False
        )
        assert reply.headers["cache-control"] == "no-store"
        overview.side_effect = RuntimeError("private")
        failure = client.get("/internal/operations", headers=headers)
        assert failure.status_code == 503 and failure.json() == {}


def test_local_webhook_restart_retry_and_recovery(environment, monkeypatch):
    receipts = []

    class Sink(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            receipts.append(
                (self.headers["Idempotency-Key"], json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            )
            self.send_response(503 if len(receipts) == 1 else 202)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Sink) as sink, httpx.Client(trust_env=False) as client:
        thread = threading.Thread(target=sink.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setenv("OPS_WEBHOOK_URL", f"http://127.0.0.1:{sink.server_port}/notify")
            with closing(ops.database()) as db:
                ops.record(db, {"state": True}, 1)
                assert ops.deliver(db, client, 1) == 0
                ops.record(db, {"state": True}, 2)
                assert ops.deliver(db, client, 2) == 1
            with closing(ops.database()) as db:
                ops.record(db, {"state": True}, 3)
                ops.record(db, {"state": False}, 4)
                ops.record(db, {"state": False}, 5)
                assert ops.deliver(db, client, 5) == 2
                assert len(receipts) == 1
                assert ops.deliver(db, client, 7) == 1
                assert ops.deliver(db, client, 8) == 0
            assert receipts[0] == receipts[1]
            assert [r[1]["state"] for r in receipts] == ["firing", "firing", "resolved"]
            assert all(set(body) == {"service", "timestamp", "id", "event", "state"} for _, body in receipts)
            assert environment not in str(receipts)
        finally:
            sink.shutdown()
            thread.join()


def test_probe_denies_missing_flags_and_open_dashboard(environment):
    def response(request):
        if request.url.path != "/internal/operations":
            assert "authorization" not in request.headers
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        alarms, safe = ops.probe(client)
        assert alarms["probe"] and alarms["access"] and not safe


def test_missing_probe_breaks_both_streaks(environment):
    with closing(ops.database()) as db:
        ops.record(db, {"coach_loss": True}, 1)
        ops.record(db, {"coach_loss": False, "capacity": True}, 2)
        ops.record(db, {"probe": True}, 3)
        ops.record(db, {"coach_loss": False, "capacity": True, "probe": False}, 4)
        assert dict(db.execute("SELECT name,active FROM signals")) == {"coach_loss": 1, "capacity": 0, "probe": 0}
        ops.record(db, {"coach_loss": False, "capacity": True}, 5)
        assert dict(db.execute("SELECT name,active FROM signals"))["coach_loss"] == 0
        assert dict(db.execute("SELECT name,active FROM signals"))["capacity"] == 1


def test_rollback_waits_for_failed_release_receipt(environment, monkeypatch):
    monkeypatch.setenv("OPS_WEBHOOK_URL", "https://alerts.invalid/notify")
    receipts = []

    def receive(request):
        assert request.url.host == "alerts.invalid"
        receipts.append(json.loads(request.content)["event"])
        if receipts == ["deployment"]:
            return httpx.Response(307, headers={"Location": "https://other.invalid/"})
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(receive), follow_redirects=True) as client:
        with closing(ops.database()) as db, db:
            ops.enqueue(db, "deployment", "failed", 1)
            ops.enqueue(db, "rollback", "restored", 2)
        with closing(ops.database()) as db:
            assert ops.deliver(db, client, 2) == 2
            with db:
                ops.enqueue(db, "access", "firing", 3)
            assert ops.deliver(db, client, 3) == 2
            assert ops.deliver(db, client, 7) == 1
            assert ops.deliver(db, client, 8) == 0
        assert receipts == ["deployment", "access", "deployment", "rollback"]


@pytest.mark.parametrize("prefix", [b" " * 4096, b'{"extra":false,', b'{"paused":false,', b"[" * 1100])
def test_release_rejects_ambiguous_or_oversized_probe(environment, prefix):
    flags = dict.fromkeys(ops.FLAGS, False)
    body = json.dumps(dict(flags, paused=True, drained=True)).encode()
    payload = prefix + (body[1:] if prefix.endswith(b",") else body)

    def respond(request):
        if request.url.path == "/internal/operations":
            return httpx.Response(200, content=payload)
        return httpx.Response(401 if request.url.path == "/api/operations" else 200)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        alarms, safe = ops.probe(client)
        assert alarms["probe"] and not safe


@pytest.mark.parametrize("issue", ["second", "public", "host", "protocol", "missing"])
def test_preflight_rejects_unsafe_release_before_recreation(monkeypatch, issue):
    stack = release.Stack("fixture", ["compose.yaml"])
    services = {name: {"ports": [{"target": port, "host_ip": "127.0.0.1"}]} for name, port in release.PORTS.items()}
    dashboard = services["dashboard"]
    if issue == "second":
        dashboard["ports"].append({"target": 3000, "host_ip": "0.0.0.0"})
    elif issue == "public":
        dashboard["ports"][0].pop("host_ip")
    elif issue == "host":
        dashboard["network_mode"] = "host"
    elif issue == "protocol":
        dashboard["ports"][0]["protocol"] = "udp"
    else:
        dashboard.pop("ports")
    command = Mock(return_value=json.dumps({"services": services}))
    monkeypatch.setattr(release, "command", command)
    with pytest.raises(RuntimeError, match="Unsafe release"):
        stack.apply(dict.fromkeys(release.SERVICES, "fixture"))
    command.assert_called_once()
    assert "config" in command.call_args.args


@pytest.mark.parametrize("issue", ["extra", "second", "public", "invalid", "absent"])
def test_runtime_rejects_unexpected_port_bindings(environment, monkeypatch, issue):
    stack = release.Stack("fixture", ["compose.yaml"])
    monkeypatch.setattr(stack, "container", lambda name: name)
    ports = {"3000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "3010"}]}
    if issue == "extra":
        ports["9000/tcp"] = [{"HostIp": "::", "HostPort": "9000"}]
    elif issue == "second":
        ports["3000/tcp"].append({"HostIp": "0.0.0.0", "HostPort": "3011"})
    elif issue == "public":
        ports["3000/tcp"][0]["HostIp"] = "0.0.0.0"
    elif issue == "invalid":
        ports["3000/tcp"][0]["HostPort"] = "65536"
    else:
        ports.clear()
    backend = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8111"}], "9001/tcp": None}
    monkeypatch.setattr(release, "command", Mock(side_effect=[json.dumps(backend), json.dumps(ports)]))
    with pytest.raises(RuntimeError):
        stack.ports()
    assert ops.endpoint("OPS_BACKEND") == "http://127.0.0.1:8000"


@pytest.mark.parametrize("case", ["accepted", "unsafe", "failed", "interrupted"])
def test_release_paths(environment, monkeypatch, case):
    monkeypatch.setattr(release, "validate", lambda images: None)
    stack = Mock()
    stack.pair.return_value = {"backend": "old", "dashboard": "old"}
    candidate = {"backend": "new", "dashboard": "new"}
    with closing(ops.database()) as db:
        if case == "accepted":
            assert release.rollout(db, stack, None, "p", candidate) == "accepted"
            stack.apply.assert_called_once_with(candidate)
        elif case == "unsafe":
            stack.check.side_effect = RuntimeError()
            with pytest.raises(RuntimeError):
                release.rollout(db, stack, None, "p", candidate)
            stack.apply.assert_not_called()
        else:
            stack.apply.side_effect = [
                KeyboardInterrupt() if case == "interrupted" else RuntimeError(),
                RuntimeError(),
                None,
            ]
            with pytest.raises(RuntimeError, match="Rollback"):
                release.rollout(db, stack, None, "p", candidate)
            with pytest.raises(RuntimeError, match="Recover"):
                release.rollout(db, stack, None, "p", candidate)
            assert release.rollout(db, stack, None, "p", None) == "restored"
            assert stack.apply.call_args.args[0] == stack.pair.return_value
        assert not db.execute("SELECT * FROM releases").fetchall()
