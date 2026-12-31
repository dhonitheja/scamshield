"""AWS KMS signing handles. Only public keys and signatures cross the provider boundary."""

import os
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

SPECS = {
    "Ed25519": ("ECC_NIST_EDWARDS25519", "ED25519_SHA_512", ed25519.Ed25519PublicKey),
    "ML-DSA-65": ("ML_DSA_65", "ML_DSA_SHAKE_256", mldsa.MLDSA65PublicKey),
}
ARN = re.compile(r"arn:aws:kms:([a-z]{2}-[a-z-]+-[0-9]+):([0-9]{12}):key/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")


class SigningHandle:
    def __init__(self, client, arn, alg):
        self.client = client
        self.arn = arn
        spec, self.algorithm, public_type = SPECS[alg]
        meta = client.describe_key(KeyId=arn)["KeyMetadata"]
        if (
            meta["Arn"] != arn
            or meta["Origin"] != "AWS_KMS"
            or meta["KeyManager"] != "CUSTOMER"
            or meta["KeyState"] != "Enabled"
            or meta["Enabled"] is not True
            or meta["KeyUsage"] != "SIGN_VERIFY"
            or meta["KeySpec"] != spec
            or meta.get("MultiRegion") is not False
            or meta.get("CustomKeyStoreId")
            or self.algorithm not in meta["SigningAlgorithms"]
        ):
            raise RuntimeError("Ineligible KMS key")
        reply = client.get_public_key(KeyId=arn)
        if (
            reply["KeyId"] != arn
            or reply["KeySpec"] != spec
            or reply["KeyUsage"] != "SIGN_VERIFY"
            or self.algorithm not in reply["SigningAlgorithms"]
        ):
            raise RuntimeError("Unexpected KMS key metadata")
        self.public = serialization.load_der_public_key(reply["PublicKey"])
        if not isinstance(self.public, public_type):
            raise RuntimeError("Unexpected KMS public key")

    def public_key(self):
        return self.public

    def sign(self, message):
        if not 0 < len(message) <= 4096:
            raise ValueError("Manifest exceeds KMS RAW message bound")
        response = self.client.sign(KeyId=self.arn, Message=message, MessageType="RAW", SigningAlgorithm=self.algorithm)
        if response["KeyId"] != self.arn or response["SigningAlgorithm"] != self.algorithm:
            raise RuntimeError("Unexpected KMS signature metadata")
        self.public.verify(response["Signature"], message)
        return response["Signature"]


def connect(region):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "kms",
        region_name=region,
        config=Config(
            ignore_configured_endpoint_urls=True, connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 1}
        ),
    )


def load():
    arns = {"Ed25519": os.environ["VAULT_ED25519_ARN"], "ML-DSA-65": os.environ["VAULT_MLDSA65_ARN"]}
    matches = [ARN.fullmatch(arn) for arn in arns.values()]
    if not all(matches) or matches[0].groups() != matches[1].groups() or len(set(arns.values())) != 2:
        raise ValueError("Two distinct same-account regional KMS key ARNs required")
    client = connect(matches[0].group(1))
    return {a: SigningHandle(client, arn, a) for a, arn in arns.items()}
