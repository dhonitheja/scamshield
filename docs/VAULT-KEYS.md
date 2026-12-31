# Independent evidence signing

Production signers require the [AWS KMS provider](VAULT-KMS.md). The encrypted file workflow below is for the isolated software lab. Production workers reject software-only active registries.

## Trust boundary

One Linux signer serves one household. The worker sends a validated evidence job through a private Unix socket. The signer checks the owner, event schema, sequence, closure and active registry, builds the manifest and signs with Ed25519 and ML-DSA-65. The worker reconstructs that manifest and verifies both signatures before storage. A signer failure leaves the job queued until retry or retention expiry. Keep the socket out of every other service, including the reader. A compromised worker could submit fabricated but validly formatted jobs. Signatures establish integrity and signing origin, not truth of the underlying call.

The signer has no network, Redis, database or telephony credentials. Encrypted PKCS#8 files and their unlock secret are available only to the signer and authorized custodians. This is software custody. A compromised host administrator or signer process can access key material. Hardware-backed non-exportable signing and independent administrator controls require separate deployment work. Keep real capture disabled.

## Provision and rotate

Use a dedicated restricted Linux administration host outside the repository. Provision a different high-entropy passphrase file for each generation through the secret manager. Use at least 32 random bytes. Preserve the exact bytes including any newline. Keep private directories mode 0700 and files 0600 or stricter. Do not put the secret itself on a command line or in Compose environment variables.

```sh
python -m backend.vault.key_admin init "$GEN1" --password-file "$SECRET1"
```

Each action creates a new directory and refuses overwrites. Publish only registry.json to a public-key-only directory. Deliver the printed SHA-256 pin through an independently controlled channel. Archive receipt.json with the change ticket, custodian approvals, time and reason in a separate immutable audit store. The receipt itself is unsigned. Protect the latest approved pin against rollback. A party able to replace both registry and pin can substitute trust.

For rotation set VAULT_REGISTRY_SHA256 to the current independently approved pin. Stop the signer and worker and suspend exports during the change. Account for jobs approaching their retention deadline.

```sh
python -m backend.vault.key_admin rotate "$GEN2" --previous "$GEN1/registry.json" --password-file "$SECRET2"
```

Both previous keys become retired. Their signatures remain verifiable and they cannot be selected for new signing. Remove old private material from the signing host and retire its secret under custody policy. A retired key alone cannot prove when a signature was made. If compromise is suspected, revoke the pair.

## Revoke

Stop signing and exports immediately. Select either full key ID from the current registry. With the approved current pin, run:

```sh
python -m backend.vault.key_admin revoke "$REVISION" --previous "$CURRENT/registry.json" --key-id "$KEY_ID"
```

Both members of the selected pair are revoked. Every affected bundle fails verification and export regardless of claimed date. Preserve original bytes for investigation. Existing offline copies cannot be recalled. Distribute the latest registry and pin to all verifiers. Revoking the active pair leaves signing disabled. Generate a replacement using rotate against the revocation revision with its new pin. Revoking a retired pair leaves the current private material unchanged. Revocation revisions contain no private keys. Never roll back the registry to undo a revocation.

## Runtime and recovery

Use compose.vault-signer.yaml after compose.vault.yaml for the synthetic lab. It replaces the worker's local key mounts. The standalone lab still uses synthetic credentials and is unsuitable for public deployment. Do not import legacy lab keys into a production registry. Retain a separate pinned lab registry only for historical synthetic checks.

- VAULT_KEYS_DIR points to the active keys subdirectory, readable only by signer UID 10002. VAULT_PASSWORD_FILE points to its separately mounted secret.
- VAULT_PUBLIC_DIR holds only registry.json, readable by all three services. Supply the matching VAULT_REGISTRY_SHA256 independently to each service. VAULT_OWNER must identify the same household throughout.
- VAULT_IPC_DIR is an empty private runtime directory owned by 10002:10001 with mode 0710. The worker runs as 10001:10001 and mounts it read-only. Its group can traverse the directory to reach the known socket path without listing its contents. Run one signer per directory.
- Recreate signer, reader and worker with the approved revision. Check one synthetic seal, verification and export, previous generation policy and denial using a stale pin. Verify the worker has no private mounts. Keep old images that require private keys in the worker out of rollback plans.
- For command-line verification set SCAMSHIELD_ENV=production and VAULT_REGISTRY_SHA256 to the latest approved pin before invoking backend.vault.crypto. A stale verifier holding both old configuration and old registry will not learn of revocations automatically.

## Offline rehearsal

With cached postgres:17-alpine and scamshield-vault:local images, run `sh scripts/custody_smoke.sh`. This uses a disposable private PostgreSQL database, a networkless signer and a separate worker fixture. It generates temporary keys and confirms successful original signing, rotation, historical verification and revocation enforcement. The fixture derives its own test pins. Never use that distribution method with real evidence.
