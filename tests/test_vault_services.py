"""From local setup to post-commit retry, with fake database and queue boundaries."""

import json
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fakeredis.aioredis import FakeRedis
from backend.app.state_machine import CallStateMachine
from backend.vault import api, capture, crypto, fixture, setup_local, worker, store
from backend.vault.profile import Job, DEMO
from fastapi.testclient import TestClient


def test_production_registry_pin(monkeypatch):
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.delenv("VAULT_REGISTRY_SHA256", raising=False)
    raw = b'{"fixture":{}}'
    with pytest.raises(RuntimeError):
        crypto.trusted_registry(raw)
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", crypto.digest(raw))
    assert crypto.trusted_registry(raw) == {"fixture": {}}
    with pytest.raises(RuntimeError):
        crypto.trusted_registry(b'{"replacement":{}}')


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    setup_local.main()
    root = tmp_path / ".vault-local"
    with pytest.raises(FileExistsError):
        setup_local.main()
    keys = crypto.load_keys(root / "keys", (root / "keypass").read_bytes())
    registry = root / "trust" / "registry.json"
    return keys, registry


@pytest.fixture
def message(monkeypatch):
    for key, value in {
        "TWILIO_AUTH_TOKEN": "synthetic-only",
        "PUBLIC_BASE_URL": "https://example.test",
        "VAULT_QUEUE_URL": "redis://queue",
        "EVIDENCE_VAULT_ENABLED": "1",
        "VAULT_CAPTURE_APPROVED": "1",
    }.items():
        monkeypatch.setenv(key, value)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    with patch.object(capture, "Redis") as queue:
        factory = queue.from_url
        send = AsyncMock(return_value=1)
        factory.return_value.__aenter__.return_value.eval = send
        fixture.simulate(True)
        assert send.await_count == 1
        raw = send.await_args.args[-1]
        assert "Synthetic Alice" not in raw and "123456" not in raw
        events = json.loads(raw)["events"]
        actions = [e["data"]["action"] for e in events if e["data"]["kind"] == "action"]
        assert actions == ["transfer", "transfer", "whisper", "contain"]
        return raw


def test_seal_retry_and_offline(config, message, monkeypatch, tmp_path):
    keys, reg = config
    trust = crypto.parse(reg.read_bytes())
    job = Job.model_validate_json(message)

    def submit():
        worker.process(message, keys, trust, "test", 24)

    with patch.object(worker, "connect") as conn:
        db = conn.return_value.__enter__.return_value
        submit()
        sealed = db.execute.call_args.args[1][-1]
        db.execute.return_value.fetchone.side_effect = [None, (sealed,), None, (sealed,)]
        submit()
        changed = job.model_copy(deep=True)
        start = changed.events[0].data
        start.attestation = "fail" if start.attestation == "pass" else "pass"
        with pytest.raises(worker.InvalidJob, match="conflicting"):
            worker.process(changed.model_dump_json(), keys, trust, "test", 24)
        for stored in (None, (b"{",), (b'{"events":[]}',)):
            db.execute.return_value.fetchone.side_effect = [None, stored]
            with pytest.raises(RuntimeError, match="Unverified existing"):
                submit()
        invalid = crypto.parse(sealed)
        invalid["signatures"]["Ed25519"] = ""
        db.execute.return_value.fetchone.side_effect = [None, (json.dumps(invalid).encode(),)]
        with pytest.raises(RuntimeError, match="Unverified existing"):
            submit()
        with pytest.raises(ValueError, match="retention"):
            worker.process(message, keys, trust, "test", 0)
        with pytest.raises(RuntimeError):
            worker.process(message, keys, {}, "test", 24)
    bundle = tmp_path / "export.json"
    bundle.write_bytes(sealed)
    monkeypatch.setattr(sys, "argv", ["verify", str(bundle), str(reg), job.incident, "test"])
    assert crypto.main() == 0
    bundle.write_bytes(b"[]")
    assert crypto.main() == 1
    bundle.write_bytes(b"{")
    assert crypto.main() == 1


def test_demo_read_isolation(message, config, monkeypatch):
    keys, reg = config
    job = Job.model_validate_json(message)
    job.incident = DEMO
    bundle = crypto.seal(job, keys, "test")
    monkeypatch.setenv("VAULT_OWNER", "test")
    monkeypatch.setenv("VAULT_ACCESS_TOKEN", "b" * 40)
    with (
        patch.object(api, "connect") as conn,
        patch.object(api, "Path", return_value=reg),
        TestClient(api.app, headers={"Authorization": "Bearer " + "b" * 40}) as client,
    ):
        route = "/vault-api/incidents"
        db = conn.return_value.__enter__.return_value
        db.execute.return_value.fetchall.return_value = [(DEMO, "now")]
        assert client.get(route).json()[0]["incident"] == DEMO
        route += "/" + DEMO
        db.execute.return_value.fetchone.return_value = None
        assert client.get(route).status_code == 404
        db.execute.return_value.fetchone.return_value = (json.dumps(bundle).encode(),)
        assert not client.get(route + "?tamper=true").json()["result"]["verified"]
        assert client.get(route).json()["result"]["verified"]
        reg.unlink()
        assert client.get(route).status_code == 503


def test_restart_and_shutdown(config, message, monkeypatch):
    keys, reg = config
    monkeypatch.setenv("VAULT_RETENTION_HOURS", "24")
    monkeypatch.setenv("VAULT_QUEUE_URL", "redis://queue")
    monkeypatch.setenv("VAULT_OWNER", "test")
    monkeypatch.setattr(worker, "load_keys", lambda *_: keys)
    monkeypatch.setattr(worker, "Path", lambda _: reg)
    client = MagicMock()
    monkeypatch.setattr(worker.redis.Redis, "from_url", lambda *a, **k: client)
    message = message.encode()
    ref = capture.JOB_PREFIX.encode() + b"a" * 32
    client.lindex.side_effect = [ref, ref, b"{}", ref, None, KeyboardInterrupt()]
    client.get.side_effect = [message, message, None]
    with (
        patch.object(worker, "process", side_effect=[ConnectionError(), None, worker.InvalidJob()]) as process,
        patch.object(worker.time, "sleep"),
        pytest.raises(KeyboardInterrupt),
    ):
        worker.run()
    assert process.call_count == 3
    assert client.eval.call_count == 3
    assert client.eval.call_args_list[0].args == (worker.ACK, 2, capture.QUEUE, ref, ref)
    assert client.eval.call_args_list[1].args == (worker.ACK, 1, capture.QUEUE, b"{}")
    assert client.eval.call_args_list[2].args == (worker.ACK, 1, capture.QUEUE, ref)


@pytest.mark.parametrize("invalid", ["calendar", "overflow", "integer"])
def test_invalid_input_never_reaches_signer(message, invalid):
    job = json.loads(message)
    if invalid == "calendar":
        job["events"][0]["at"] = "2026-02-30T00:00:00.000+00:00"
    elif invalid == "overflow":
        job["events"][-1]["at"] = "9999-12-31T23:59:59.999+00:00"
    else:
        job["events"][-1]["data"]["turn"] = 2**60
    with patch.object(worker.signer, "remote") as signer, pytest.raises(worker.InvalidJob):
        worker.process(json.dumps(job), None, {}, "test", 24)
    signer.assert_not_called()


def test_storage_failure_preserves_pending_job(config, message, monkeypatch, caplog):
    keys, reg = config
    monkeypatch.setenv("VAULT_RETENTION_HOURS", "24")
    monkeypatch.setenv("VAULT_OWNER", "test")
    monkeypatch.setattr(worker, "load_keys", lambda *_: keys)
    monkeypatch.setattr(worker, "Path", lambda _: reg)
    client = MagicMock()
    monkeypatch.setattr(worker.redis.Redis, "from_url", lambda *a, **k: client)
    ref = capture.JOB_PREFIX.encode() + b"b" * 32
    client.lindex.side_effect = [ref, KeyboardInterrupt()]
    client.get.return_value = message.encode()
    with (
        patch.object(worker, "connect", side_effect=ValueError("private storage detail")),
        patch.object(worker.time, "sleep") as retry,
        pytest.raises(KeyboardInterrupt),
    ):
        worker.run()
    retry.assert_called_once_with(1)
    client.eval.assert_not_called()
    assert "vault_unavailable" in caplog.text and "private storage detail" not in caplog.text


def test_retention_role(monkeypatch):
    monkeypatch.setenv("VAULT_DATABASE_URL", "postgresql://example.invalid/db")
    for role in ["WRITER", "READER", "RETENTION"]:
        monkeypatch.setenv(role + "_PASSWORD", "example")
    with patch.object(store.psycopg, "connect") as conn:
        db = conn.return_value.__enter__.return_value
        store.initialize()
        assert db.execute.call_count == 4
        db.execute.return_value.rowcount = 1
        assert store.purge() == 1
        assert "expires<=now()" in db.execute.call_args.args[0]
