import secrets
import sys
import os
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.vault import crypto, worker, api, key_admin, signer, profile


def test_admin_commands(tmp_path, monkeypatch, capsys):
    password = tmp_path / "unlock"
    secret = secrets.token_hex(32)
    password.write_text(secret)
    first, second, third = (tmp_path / name for name in ("generation1", "generation2", "revision3"))
    mask = os.umask(0o077)
    try:
        for action, directory, previous in (
            ("init", first, None),
            ("rotate", second, first),
            ("revoke", third, second),
        ):
            args = ["key_admin", action, str(directory)]
            if previous:
                args.extend(["--previous", str(previous / "registry.json")])
            if action == "revoke":
                args.extend(["--key-id", next(iter(crypto.parse((first / "registry.json").read_bytes())))])
            else:
                args.extend(["--password-file", str(password)])
            monkeypatch.setattr(sys, "argv", args)
            key_admin.main()
            raw = (directory / "registry.json").read_bytes()
            pin = crypto.digest(raw)
            assert capsys.readouterr().out.strip() == "Registry SHA-256 " + pin
            assert secret.encode() not in raw and b"PRIVATE KEY" not in raw
            monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
        assert not (third / "keys").exists()
    finally:
        os.umask(mask)


def test_forged_signer_response_cannot_reach_database(custody, monkeypatch):
    job, keys, path = custody
    trust = crypto.trusted_registry(path.read_bytes())
    monkeypatch.setenv("VAULT_SIGNER_SOCKET", "fixture")
    substituted = crypto.seal(job, keys, "different")["signatures"]
    with (
        patch.object(signer.socket, "AF_UNIX", 1, create=True),
        patch.object(signer.socket, "socket"),
        patch.object(signer, "receive", return_value=substituted),
        patch.object(worker, "connect") as connect,
    ):
        with pytest.raises(RuntimeError, match="signer unavailable"):
            worker.process(job.model_dump_json(), None, trust, "lab", 24)
        connect.assert_not_called()


@pytest.fixture
def custody(tmp_path, monkeypatch):
    password = secrets.token_bytes(48)
    root = tmp_path / "first"
    pin = key_admin.update("init", root, password=password)
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
    job = profile.Job(
        incident=profile.DEMO,
        count=2,
        events=[
            profile.Event(seq=1, at=profile.now(), data=profile.Start(attestation="unknown")),
            profile.Event(
                seq=2,
                at=profile.now(),
                data=profile.Assessment(
                    state="MESSAGE_CLOSED", turn=1, previous=0, risk=0, peak=0, reasons=[], kinship="unknown", quotes=[]
                ),
            ),
        ],
    )
    return job, crypto.load_keys(root / "keys", password), root / "registry.json"


def test_rotate_revoke_and_export(custody, tmp_path, monkeypatch):
    job, keys, path = custody
    request = {"owner": "lab", "job": job.model_dump()}
    bundle = crypto.seal(job, keys, "lab")
    new = tmp_path / "second"
    secret = secrets.token_bytes(40)
    pin = key_admin.update("rotate", new, previous=path, password=secret)
    receipt = json.loads((new / "receipt.json").read_bytes())
    assert receipt["previous"] == crypto.digest(path.read_bytes()) and receipt["registry"] == pin
    assert len(receipt["active"]) == 2
    reg = new / "registry.json"
    with pytest.raises(RuntimeError):
        crypto.trusted_registry(reg.read_bytes())
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
    with pytest.raises(RuntimeError):
        signer.sign_request(request, keys, "lab", reg)
    trust = crypto.trusted_registry(reg.read_bytes())
    assert crypto.verify(bundle, trust, job.incident, "lab")["verified"]
    current = crypto.load_keys(new / "keys", secret)
    latest = crypto.seal(job, current, "lab")
    assert signer.sign_request(request, current, "lab", reg)
    with pytest.raises(ValueError):
        signer.sign_request(request, current, "other", reg)
    kid = bundle["manifest"]["keys"]["ML-DSA-65"]
    rev = tmp_path / "revoked"
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", key_admin.update("revoke", rev, previous=reg, key_id=kid))
    path = rev / "registry.json"
    trust = crypto.trusted_registry(path.read_bytes())
    assert all(trust[k]["status"] == "revoked" for k in bundle["manifest"]["keys"].values())
    assert not crypto.verify(bundle, trust, job.incident, "lab")["verified"]
    assert crypto.verify(latest, trust, job.incident, "lab")["verified"]
    monkeypatch.setenv("VAULT_OWNER", "lab")
    token = secrets.token_hex(32)
    monkeypatch.setenv("VAULT_ACCESS_TOKEN", token)
    with (
        patch.object(api, "Path", return_value=path),
        patch.object(api, "read", return_value=json.dumps(bundle).encode()),
        TestClient(api.app, headers={"Authorization": "Bearer " + token}) as client,
    ):
        url = "/vault-api/incidents/" + job.incident + "/export"
        assert client.get(url).status_code == 409
        monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
        assert client.get(url).status_code == 503


def test_emergency_stop_and_replacement(custody, tmp_path, monkeypatch):
    job, keys, path = custody
    kid = next(iter(crypto.registry(keys)))
    stopped = tmp_path / "stop"
    pin = key_admin.update("revoke", stopped, previous=path, key_id=kid)
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
    reg = stopped / "registry.json"
    with pytest.raises(RuntimeError):
        signer.sign_request({"owner": "lab", "job": job.model_dump()}, keys, "lab", reg)
    with pytest.raises(ValueError):
        key_admin.update("revoke", tmp_path / "again", previous=reg, key_id=kid)
    with pytest.raises(RuntimeError):
        key_admin.update("rotate", tmp_path / "rollback", previous=path, password=secrets.token_bytes(40))
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.delenv("VAULT_SIGNER_SOCKET", raising=False)
    with pytest.raises(RuntimeError):
        worker.run()
    with pytest.raises(RuntimeError):
        worker.process(job.model_dump_json(), keys, crypto.registry(keys), "lab", 24)
    with pytest.raises(RuntimeError):
        worker.process(job.model_dump_json(), None, crypto.trusted_registry(reg.read_bytes()), "lab", 24)
    replacement = tmp_path / "replacement"
    with pytest.raises(ValueError, match="software keys"):
        key_admin.update("rotate", replacement, previous=reg, password=secrets.token_bytes(40))
    monkeypatch.setenv("SCAMSHIELD_ENV", "development")
    key_admin.update("rotate", replacement, previous=reg, password=secrets.token_bytes(40))
    assert crypto.parse((replacement / "registry.json").read_bytes())[kid]["status"] == "revoked"
