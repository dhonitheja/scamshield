# Hardware-backed vault signing

## Scope

The production signer uses AWS KMS to sign one canonical evidence manifest twice. Each call sends the raw manifest, including the pseudonymous owner and incident IDs, closure time, event-chain digest, public fingerprints and policy metadata. The event list, audio and transcripts stay outside the KMS requests. Confirm that the region and these metadata transfers meet privacy requirements before use. Never enable SDK debug logging.

| Evidence algorithm | AWS KMS key spec | Sign operation |
| --- | --- | --- |
| Ed25519 | ECC_NIST_EDWARDS25519 | ED25519_SHA_512, RAW |
| ML-DSA-65 | ML_DSA_65 | ML_DSA_SHAKE_256, RAW |

Only enabled, customer-managed, single-Region SIGN_VERIFY keys with AWS_KMS origin are supported. The signer uses immutable key ARNs in the commercial AWS partition, rejects aliases and imported keys, and checks DER public keys against an independently pinned registry. Each returned signature must verify locally. An unavailable provider, denied request or disabled key stops signing. Never substitute a software key. Jobs waiting past retention can still expire.

AWS describes its [asymmetric key custody](https://docs.aws.amazon.com/kms/latest/developerguide/symmetric-asymmetric.html) and [supported signing algorithms](https://docs.aws.amazon.com/kms/latest/developerguide/symm-asymm-choose-key-spec.html). The application holds public keys and permission to request signatures. It has no private-key export operation. The software checks provider metadata and trust pins. It does not independently attest the provider hardware. A compromised signing identity can request signatures until access is removed.

## Provisioning and separation of duties

1. Keep capture and public ingress disabled. Review region support, cost, incident policy and KMS quotas. Use one pair per household per generation. Each accepted job normally uses two signing requests.
2. Review infra/vault-keys.yaml with separate custodian and workload IAM roles. The custodian deploys the stack using a role authorized to create and administer keys. The workload may describe keys, read public keys and sign with the specified algorithm. Never give it key policy or grant administration. Restrict workload trust to the approved identity issuer, audience and subject. Audit policy changes independently. Retained keys continue to exist after stack deletion and may incur charges.
3. On the administration host install the pinned boto3 and vault dependencies. Set SCAMSHIELD_ENV=production and provide VAULT_ED25519_ARN and VAULT_MLDSA65_ARN from the reviewed stack outputs through protected configuration. Compare both public fingerprints with an independent custodian read. Run `python -m backend.vault.key_admin init "$GENERATION" --kms`. The new directory contains registry.json and receipt.json only. Do not use --password-file.
4. Publish only the reviewed registry. Distribute its approved VAULT_REGISTRY_SHA256 separately and record receipt.json under independent change control. The custody marker is enforced through this pin. Do not treat an unpinned registry as proof of hardware custody.
5. Run compose.vault-kms.yaml as a separate restricted project on the signer host. Set VAULT_OWNER, both ARNs, AWS_DEFAULT_REGION, VAULT_SIGNER_ROLE_ARN, VAULT_IDENTITY_DIR (projected, short-lived web identity file named token), VAULT_IPC_DIR, VAULT_PUBLIC_DIR and VAULT_KMS_NETWORK. Provide the signer only private egress to approved regional STS and KMS endpoints, with DNS and verifying TLS. An external Docker network alone does not enforce that restriction. Do not place raw AWS credentials in Compose.
6. Apply compose.vault-kms-clients.yaml over compose.vault.yaml for the worker and reader only. Use the same socket, owner, registry and pin. Follow VAULT-KEYS.md for socket permissions. The signer and worker share a Linux socket on the same host. Neither client receives cloud credentials or private keys. Keep the software signer overlay and lab dashboard confined to synthetic development data.
7. Set VAULT_DATA_NETWORK to a dedicated private network. Enforce outbound restrictions at the network boundary for the approved database and queue endpoints. Set VAULT_DB_CA to the trusted database CA file. Set VAULT_WRITER_ENV and VAULT_READER_ENV to separate protected files outside the repository. Each must supply its own least-privileged VAULT_DATABASE_URL with a DNS hostname, sslmode=verify-full and sslrootcert=/trust-db/ca.pem. Supply the reader access token only to the reader.
8. Give the writer and capture service an authenticated rediss:// VAULT_QUEUE_URL with no query parameters or fragment. Use separate restricted credentials and a certificate trusted by the runtime. Set SCAMSHIELD_ENV=production on the capture service as well. Validate certificate trust and service access in isolated staging before enabling capture. Never print resolved Compose secrets in logs.

## Rotation and emergency revocation

Create a fresh stack for each rotation. Stop signing and exports while changing the registry. With the current approved pin and the two new ARNs, run `python -m backend.vault.key_admin rotate "$NEXT" --previous "$CURRENT/registry.json" --kms`. Both fingerprints must be new. Record their mapping to the private stack inventory separately. Distribute the updated registry and pin, recreate the services, and verify new signing and historical verification. Disable the old keys with the custodian role. Retain their public keys for offline verification. The registry cannot downgrade a KMS generation to local keys.

For compromise, suspend signing and exports, remove the workload's access, and have the custodian disable both KMS keys immediately. Revoke the pair in the public registry using the procedure in VAULT-KEYS.md, even during a provider outage. Registry revocation blocks local trust and export. It does not disable the cloud resources. Conversely, disabling a KMS key cannot update an offline verifier. Reconcile both controls, distribute fresh pins and verify rejection before resuming any activity. Never restore an earlier trust registry during application rollback.

## Validation boundary

Run `python -m pytest tests/test_vault_kms.py tests/test_key_custody.py` offline. The SDK stub validates request shapes. Ephemeral software keys provide real test signatures. The PostgreSQL and Unix socket drill uses the separate software fixture. Neither test demonstrates physical hardware custody. Before deployment, independently validate stack creation, key policies, denied administration by the signer, successful signing, authenticated provider audit events, disablement and recovery using synthetic incidents in an approved staging account.
