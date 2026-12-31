"""Synthetic verification, fail-closed export, and voice isolation checks."""

import asyncio
import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.app.state_machine import CallSnapshot, CallState
from backend.vault import api, capture
from backend.vault.crypto import generate, registry, seal, verify, parse, load_keys, provision
from backend.vault.profile import Job, MAX_EVENTS


@pytest.fixture
def job():
    r = capture.Recorder()
    r.add("sid", "start", {"attestation": "unknown"})
    r.add(
        "sid", "assessment", {"snapshot": CallSnapshot(), "transcript": {"role": "user", "text": "Alice Smith 123456"}}
    )
    r.add("sid", "action", {"actor": "guardian", "action": "whisper", "outcome": "sent", "template": "credentials_otp"})
    r.add("sid", "assessment", {"snapshot": CallSnapshot(state=CallState.MESSAGE_CLOSED)})
    return Job.model_validate(r.pending.get_nowait()).check()


@pytest.fixture
def signed(job):
    keys = generate()
    return seal(job, keys, "family"), registry(keys), job.incident


def test_privacy_and_rotation(signed, tmp_path):
    bundle, trust, incident = signed
    assert all(x not in json.dumps(bundle["events"]) for x in ("Alice", "123456", "sid", "Smith"))
    password = b"synthetic-only"
    newer = provision(tmp_path / "keys", password)
    assert registry(load_keys(tmp_path / "keys", password)) == newer
    assert verify(bundle, trust | newer, incident, "family")["verified"]
    assert not verify(bundle, newer, incident, "family")["verified"]
    assert not verify(bundle, trust, "0" * 32, "family")["verified"]
    assert not verify(bundle, trust, incident, "other")["verified"]
    trust[next(iter(trust))]["status"] = "revoked"
    assert not verify(bundle, trust, incident, "family")["verified"]


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b["events"][1]["data"].update(risk=99),
        lambda b: b["events"].insert(2, b["events"][1]),
        lambda b: b["events"].pop(1),
        lambda b: b["events"].pop(),
        lambda b: b["events"].reverse(),
        lambda b: b["events"][0].update(incident="a" * 32),
        lambda b: b["events"][1].update(previous="f" * 64),
        lambda b: b["manifest"].update(count=2),
        lambda b: b["manifest"].update(complete=False),
        lambda b: b["manifest"].update(schema=True),
        lambda b: b["manifest"].update(owner="other"),
        lambda b: b["manifest"].update(head="0" * 64),
        lambda b: b["signatures"].pop("ML-DSA-65"),
        lambda b: b["signatures"].pop("Ed25519"),
        lambda b: b["signatures"].update({"ML-DSA-65": "AA=="}),
        lambda b: b["signatures"].update(Ed25519="AA=="),
        lambda b: b.update(publicKey="untrusted"),
    ],
)
def test_mutations(signed, change):
    original, trust, incident = signed
    bundle = deepcopy(original)
    change(bundle)
    assert not verify(bundle, trust, incident, "family")["verified"]
    assert verify(original, trust, incident, "family")["verified"]


def test_invalid_job(job):
    with pytest.raises(ValueError):
        parse('{"risk":0,"risk":1}')
    body = job.model_dump()
    body["events"][1]["data"]["raw"] = "unexpected"
    with pytest.raises(ValueError):
        Job.model_validate(body)
    job.events.pop(1)
    with pytest.raises(ValueError):
        job.check()


def test_repeated_start_and_active_limit():
    recorder = capture.Recorder()
    for i in range(65):
        recorder.add(str(i), "start", {"attestation": "unknown"})
        recorder.add(str(i), "start", {"attestation": "pass"})
    assert len(recorder.buffer) == 64
    assert all(len(r.events) == 1 and r.events[0]["data"]["attestation"] == "unknown" for r in recorder.buffer.values())


def test_oversized_and_crossed_keys(signed):
    bundle, trust, incident = signed
    with pytest.raises(ValueError):
        parse(b" " * 2_000_001)
    ids = bundle["manifest"]["keys"]
    ids["Ed25519"] = ids["ML-DSA-65"]
    assert not verify(bundle, trust, incident, "family")["verified"]
    bundle["events"] = []
    assert not verify(bundle, trust, incident, "family")["verified"]


def test_unclosed_and_saturated(monkeypatch):
    r = capture.Recorder()
    monkeypatch.setattr(capture, "_active", r)
    capture.record("x", "start", attestation="unknown")
    for _ in range(MAX_EVENTS):
        capture.record("x", "assessment", snapshot=CallSnapshot())
    capture.record("x", "assessment", snapshot=CallSnapshot(state=CallState.MESSAGE_CLOSED))
    assert r.pending.empty() and not r.buffer
    while not r.pending.full():
        r.pending.put_nowait({})
    capture.record("y", "start", attestation="unknown")
    capture.record("y", "assessment", snapshot=CallSnapshot(state=CallState.MESSAGE_CLOSED))
    assert not r.buffer


def test_busy_capture_recovers_expired_slots():
    recorder = capture.Recorder()
    for i in range(64):
        recorder.add(str(i), "start", {"attestation": "unknown"})
    expired = next(iter(recorder.buffer))
    recorder.buffer[expired].expires = 0
    recorder.add("replacement", "start", {"attestation": "unknown"})
    assert len(recorder.buffer) == 64 and expired not in recorder.buffer


@pytest.mark.parametrize(
    "hours,url", [("0", "redis://queue"), ("721", "redis://queue"), ("bad", "redis://queue"), ("24", "")]
)
def test_invalid_capture_configuration_fails_before_activation(monkeypatch, hours, url):
    monkeypatch.setenv("EVIDENCE_VAULT_ENABLED", "1")
    monkeypatch.setenv("VAULT_CAPTURE_APPROVED", "1")
    monkeypatch.setenv("VAULT_QUEUE_URL", url)
    monkeypatch.setenv("VAULT_RETENTION_HOURS", hours)

    async def scenario():
        with pytest.raises(RuntimeError, match="queue"):
            async with capture.lifespan():
                pytest.fail("invalid capture became active")
        assert capture._active is None

    asyncio.run(scenario())


def test_off_and_unavailable(monkeypatch):
    monkeypatch.setenv("VAULT_QUEUE_URL", "redis://127.0.0.1:1")
    monkeypatch.setenv("EVIDENCE_VAULT_ENABLED", "1")
    monkeypatch.delenv("VAULT_CAPTURE_APPROVED", raising=False)

    async def scenario():
        async with capture.lifespan():
            assert capture._active is None
        monkeypatch.setenv("VAULT_CAPTURE_APPROVED", "1")
        async with capture.lifespan():
            capture.record("sid", "start", attestation="unknown")
            capture.record("sid", "assessment", snapshot=CallSnapshot(state=CallState.MESSAGE_CLOSED))
            await asyncio.wait_for(capture._active.pending.join(), 4)

    from unittest.mock import AsyncMock
    from redis.exceptions import RedisError

    with patch.object(capture.Redis, "from_url") as connect:
        client = connect.return_value.__aenter__.return_value
        client.eval = AsyncMock(side_effect=RedisError("offline"))
        asyncio.run(scenario())
        assert client.eval.await_count == 3


def test_export_rechecks_owner_and_integrity(monkeypatch, signed, tmp_path):
    bundle, trust, incident = signed
    monkeypatch.setenv("VAULT_OWNER", "family")
    monkeypatch.setenv("VAULT_ACCESS_TOKEN", "a" * 40)
    registry_file = tmp_path / "registry"
    registry_file.write_text(json.dumps(trust))
    with (
        TestClient(api.app) as client,
        patch.object(api, "Path", return_value=registry_file),
        patch.object(api, "read") as read,
    ):
        url = f"/vault-api/incidents/{incident}"
        assert client.get(url).status_code == 401
        read.assert_not_called()
        client.headers["Authorization"] = "Bearer " + "a" * 40
        read.return_value = json.dumps(bundle).encode()
        assert client.get(url + "/export").status_code == 200
        read.assert_called_with(incident, "family")
        assert client.get(url + "?tamper=true").status_code == 403
        monkeypatch.setenv("VAULT_OWNER", "another")
        assert client.get(url + "/export").status_code == 409
        assert client.get(url).json()["bundle"] is None
