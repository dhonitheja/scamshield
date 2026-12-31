"""Offline KMS contract tests. No network, account credentials or hardware needed."""

import json
import secrets
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import boto3
import pytest
import rfc8785
import yaml
from botocore.stub import Stubber
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidSignature

from backend.vault import crypto, key_admin, kms, profile, signer, worker


@pytest.fixture
def provider(monkeypatch):
    client = boto3.client("kms", region_name="us-east-1", aws_access_key_id="fixture", aws_secret_access_key="fixture")
    monkeypatch.setattr(kms, "connect", lambda _: client)
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.setenv("VAULT_SIGNING_PROVIDER", "aws-kms")
    with Stubber(client) as stub:
        yield stub
        stub.assert_no_pending_responses()


def register(stub, monkeypatch, keys, *, invalid=None):
    arns = {}
    for alg, env in zip(crypto.ALGS, ["VAULT_ED25519_ARN", "VAULT_MLDSA65_ARN"], strict=True):
        uid = str(uuid4())
        arn = "arn:aws:kms:us-east-1:" + "0" * 12 + ":key/" + uid
        arns[alg] = arn
        monkeypatch.setenv(env, arn)
        spec, sign, _ = kms.SPECS[alg]
        params = dict(KeyId=arn)
        fields = dict(KeySpec=spec, SigningAlgorithms=[sign], KeyUsage="SIGN_VERIFY")
        meta = dict(
            Arn=arn,
            KeyId=uid,
            Enabled=True,
            Origin="AWS_KMS",
            KeyManager="CUSTOMER",
            KeyState="Enabled",
            MultiRegion=False,
            **fields,
        )
        stub.add_response("describe_key", {"KeyMetadata": meta | (invalid or {})}, params)
        if invalid:
            break
        der = crypto.decode(next(iter(crypto.registry({alg: keys[alg]}).values()))["public"])
        stub.add_response("get_public_key", dict(**fields, KeyId=arn, PublicKey=der), params)
    return arns


def job():
    return profile.Job(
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


def signed(stub, keys, arns, trust, owner, j, *, bad=False):
    _, manifest = crypto.prepare(j, signer.key_ids(trust), owner)
    message = rfc8785.dumps(manifest)
    for alg, key in keys.items():
        params = dict(KeyId=arns[alg], Message=message, MessageType="RAW", SigningAlgorithm=kms.SPECS[alg][1])
        sig = key.sign(b"unrelated" if bad and alg == "ML-DSA-65" else message)
        stub.add_response(
            "sign", dict(KeyId=arns[alg], Signature=sig, SigningAlgorithm=params["SigningAlgorithm"]), params
        )


def test_provider_to_worker_and_rotation(provider, tmp_path, monkeypatch):
    keys = crypto.generate()
    register(provider, monkeypatch, keys)
    root = tmp_path / "first"
    pin = key_admin.update("init", root, hardware=True)
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", pin)
    reg = root / "registry.json"
    assert {p.name for p in root.iterdir()} == {"receipt.json", "registry.json"}
    assert b"arn:" not in reg.read_bytes()
    trust = crypto.trusted_registry(reg.read_bytes())
    arns = register(provider, monkeypatch, keys)
    with patch.object(crypto, "load_keys", side_effect=AssertionError):
        handles = signer.load_signer()
    assert all(not hasattr(h, "private_bytes") for h in handles.values())
    j = job()
    req = {"owner": "lab", "job": j.model_dump()}
    signed(provider, keys, arns, trust, "lab", j, bad=True)
    with pytest.raises(InvalidSignature):
        signer.sign_request(req, handles, "lab", reg)
    signed(provider, keys, arns, trust, "lab", j)
    signatures = signer.sign_request(req, handles, "lab", reg)
    monkeypatch.setenv("VAULT_SIGNER_SOCKET", "synthetic")
    with (
        patch.object(signer.socket, "AF_UNIX", 1, create=True),
        patch.object(signer.socket, "socket"),
        patch.object(signer, "receive", return_value=signatures),
        patch.object(worker, "connect") as db,
    ):
        worker.process(j.model_dump_json(), None, trust, "lab", 24)
        bundle = json.loads(db.return_value.__enter__.return_value.execute.call_args.args[1][-1])
    assert crypto.verify(bundle, trust, j.incident, "lab")["verified"]
    with pytest.raises(ValueError):
        key_admin.update("rotate", tmp_path / "downgrade", previous=reg, password=secrets.token_bytes(48))
    new = crypto.generate()
    register(provider, monkeypatch, new)
    second = tmp_path / "second"
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", key_admin.update("rotate", second, previous=reg, hardware=True))
    reg = second / "registry.json"
    assert crypto.verify(bundle, crypto.trusted_registry(reg.read_bytes()), j.incident, "lab")["verified"]
    with pytest.raises(RuntimeError):
        signer.sign_request(req, handles, "lab", reg)
    rev = tmp_path / "rev"
    monkeypatch.setenv("VAULT_REGISTRY_SHA256", key_admin.update("revoke", rev, previous=reg, key_id=next(iter(trust))))
    reg = rev / "registry.json"
    assert not crypto.verify(bundle, crypto.trusted_registry(reg.read_bytes()), j.incident, "lab")["verified"]
    register(provider, monkeypatch, keys)
    with pytest.raises(ValueError, match="unused"):
        key_admin.update("rotate", tmp_path / "reuse", previous=reg, hardware=True)


@pytest.mark.parametrize(
    "invalid",
    [
        {"Origin": "EXTERNAL"},
        {"KeyState": "Disabled"},
        {"MultiRegion": True},
        {"KeyUsage": "ENCRYPT_DECRYPT"},
        {"KeySpec": "RSA_2048"},
        {"SigningAlgorithms": []},
    ],
)
def test_provider_rejects_invalid_keys(provider, monkeypatch, invalid):
    monkeypatch.setenv("VAULT_MLDSA65_ARN", "arn:aws:kms:us-east-1:" + "0" * 12 + ":key/" + str(uuid4()))
    register(provider, monkeypatch, crypto.generate(), invalid=invalid)
    with pytest.raises(RuntimeError):
        signer.load_signer()


def test_no_fallback(provider, monkeypatch):
    monkeypatch.setenv("VAULT_ED25519_ARN", "alias/current")
    monkeypatch.setenv("VAULT_MLDSA65_ARN", "alias/other")
    with pytest.raises(ValueError):
        signer.load_signer()
    monkeypatch.delenv("VAULT_SIGNING_PROVIDER")
    with pytest.raises(RuntimeError):
        signer.load_signer()


def test_key_disabled_after_startup(provider, monkeypatch):
    arns = register(provider, monkeypatch, crypto.generate())
    handles = signer.load_signer()
    provider.add_client_error(
        "sign",
        "DisabledException",
        expected_params={
            "KeyId": arns["Ed25519"],
            "Message": b"fixture",
            "MessageType": "RAW",
            "SigningAlgorithm": "ED25519_SHA_512",
        },
    )
    with pytest.raises(ClientError):
        handles["Ed25519"].sign(b"fixture")
    with pytest.raises(ValueError):
        handles["Ed25519"].sign(b"x" * 4097)


def test_key_stack_is_sign_only():
    resources = yaml.safe_load(Path("infra/vault-keys.yaml").read_text())["Resources"]
    assert {r["Properties"]["KeySpec"] for r in resources.values()} == {s[0] for s in kms.SPECS.values()}
    for item in resources.values():
        props = item["Properties"]
        assert props["KeyUsage"] == "SIGN_VERIFY" and props["Origin"] == "AWS_KMS" and not props["MultiRegion"]
        assert item["DeletionPolicy"] == "Retain"
        for rule in props["KeyPolicy"]["Statement"]:
            if rule["Principal"]["AWS"]["Ref"] == "SignerRoleArn":
                actions = rule["Action"]
                assert actions == "kms:Sign" or actions == ["kms:DescribeKey", "kms:GetPublicKey"]
