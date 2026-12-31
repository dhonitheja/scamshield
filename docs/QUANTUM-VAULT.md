# Quantum Evidence Vault

For separate worker and reader deployments, set `SCAMSHIELD_ENV=production` on both and provision `VAULT_REGISTRY_SHA256` through an independent trusted configuration channel. It must match the lowercase SHA-256 digest of the exact approved registry file bytes. Missing or changed registry bytes block signing and verified exports. Rotate registry files and pins together under change control, retaining trusted historical verification keys as appropriate. This check does not replace protected key custody, revocation, retention controls, consent or recovery testing. The production voice overlay still disables capture.

The [FR-020](requirements/functional/FR-020-quantum-evidence-vault.md) prototype runs locally with synthetic calls. Leave both vault flags disabled in the main stack. The lab uses its own database, queue, credentials and dashboard. Its classifier and telephone provider are simulated. Its signatures, HTTP handlers, WebSocket, database writes and verification are real.

## Review an incident

1. Open [the local vault](http://127.0.0.1:3317/vault) and paste the lab token from `.vault-local/access.txt`. Treat it like a password. Do not use a Twilio credential.
2. Choose **Synthetic · SS-2027-0042**. Check the event chain and both signatures. Choose **Simulate tampering**. The copy changes one statement. The manifest signatures remain valid but the event chain fails, so the overall verdict fails and export disappears.
3. Choose **Restore original**, then **Export signed JSON**. An incident with a hexadecimal ID shows the synthetic transfer, warning sent and senior containment action. The lab does not establish that a person heard the warning.
4. Lock the vault after review. The server hides records after 24 hours. Exported files remain under the recipient's control.

## Reproduce on a fresh Windows lab

Use Python 3.13, Docker Desktop with Linux containers and a local Chrome installation. From the repository root, use an activated development environment. Keep the generated directory out of version control, backups and cloud sync. Never reuse lab keys for real evidence.

```powershell
python -m pip install -r requirements-dev.txt -c constraints.txt
python -m pip install playwright==1.66.1
python -m backend.vault.setup_local
docker compose -f compose.vault.yaml up -d --wait db queue
docker compose -f compose.vault.yaml build worker fixture dashboard
docker compose -f compose.vault.yaml run --rm init
docker compose -f compose.vault.yaml up -d worker reader dashboard
docker compose -f compose.vault.yaml run --rm fixture
docker compose -f compose.vault.yaml run --rm fixture python -m backend.vault.fixture --whisper
$env:VAULT_CHECK_WHISPER='1'
python scripts/vault_e2e.py
```

Provision and initialize once. The setup refuses to overwrite an existing directory. For an existing lab, use `docker compose -f compose.vault.yaml up -d worker reader dashboard`. To stop the lab without removing volumes, use `docker compose -f compose.vault.yaml stop`. To physically delete expired database records, run `docker compose -f compose.vault.yaml run --rm purge`. Purge expired records before regenerating the fixed demo ID. The worker refuses to overwrite a conflicting record.

## Verify offline

Get the expected incident ID, owner and trusted public-key registry by a separate trusted channel. Never accept public keys from the evidence itself. The lab owner is `lab`. The browser test writes the original and edited JSON under `.vault-local`.

```powershell
python -m backend.vault.crypto .vault-local/original.json .vault-local/trust/registry.json SS-2027-0042 lab
python -m backend.vault.crypto .vault-local/changed.json .vault-local/trust/registry.json SS-2027-0042 lab
python -m scripts.vault_benchmark .vault-local/original.json .vault-local/trust/registry.json
```

Add `--check` to exit with status 1 if any measured p95 exceeds 20 ms for sealing or 10 ms for verification. The benchmark reports all sizes before exiting. It uses the 190th fastest of 200 timed runs after 10 warm-ups. Compare runs on the same hardware under similar load. This measures local processing with in-memory keys and excludes live voice latency.

The verifier exits 0 for a verified bundle and 1 for a failed check. The benchmark accepts `--openssl` when OpenSSL 3.5+ with ML-DSA support is on PATH. Both signatures cover the same canonical manifest. Its final digest and event count bind the event sequence. Signatures attest only to the supplied record. They cannot prove that fraud occurred or detect rollback of the entire archive without independent checkpoints.

## Data path and limits

- The voice process requires `EVIDENCE_VAULT_ENABLED=1`, `VAULT_CAPTURE_APPROVED=1` and an owner-specific `VAULT_QUEUE_URL`. The synthetic fixture alone enables these settings. No signing key, database credential or cryptography dependency is required by the live backend.
- A signed inbound voice webhook starts a random incident. The in-memory producer records approved categories, risk transitions, identity outcomes, control events and only exact approved excerpts. It discards other free text. The call identifier is hashed for an in-memory lookup and excluded from the record. The fixture's demo ID is fixed.
- A single process tracks up to 64 active calls, 256 events each, for up to two hours. Closure queues a complete batch without awaiting network calls. The in-memory delivery buffer holds 32 batches. The Redis queue holds 64 references. Each payload expires independently after 24 hours by default. Set the same `VAULT_RETENTION_HOURS` on the producer and worker. The worker skips expired references and checks retention against the call closure time before storage. On overload or a crash before delivery, evidence can be lost. Treat a missing record as unavailable. Never infer that a call was safe.
- When both capture flags are on, startup requires a queue URL and a retention period of 1–720 hours. The default is 24 hours. Configuration checks do not prove queue connectivity. If capture is disabled, the voice process does not initialize a vault queue.
- The worker checks timestamps, sequence, closure and canonical encoding before signing. The lab uses encrypted PKCS#8 keys. Production requires the isolated KMS signer. The worker verifies both signatures and commits to PostgreSQL before acknowledging a successful write. Only a verified existing record with matching events counts as an accepted duplicate. A separate read service checks the bearer token, owner, expiry and integrity before export. The lab has one owner and separate writer, reader and retention roles.
- On `vault_unavailable`, the worker retries the oldest entry with backoff up to 30 seconds. This includes signer failures, storage errors and unreadable or unverified prior evidence. The pending entry can block later jobs until recovery or payload expiry. Alert on repeated failures and queue growth. Check signer health, trust pins and database integrity before the retention deadline. Do not delete the original evidence, disable verification or extend expiry to clear a backlog. Invalid inputs, expired records and conflicts with a verified record are discarded with `vault_invalid_or_expired`. Missing payloads produce `vault_job_expired`.
- The dashboard is at `/vault`. Only builds configured with `VAULT_ORIGIN` proxy the vault API. Standard voice routes, risk policy and caregiver credentials are independent.

## Before real capture

Use the [hardware-backed signing deployment guide](VAULT-KMS.md) for production key provisioning, KMS role separation and the required cloud validation gates.

See [independent evidence signing](VAULT-KEYS.md) for the isolated signer, key rotation, emergency revocation and offline recovery drill. Production workers refuse the legacy local-key mode.

Keep this a synthetic pilot until the deployment has consent and retention policies, encrypted storage and backups, automatic purge, protected signing keys, audited key rotation and revocation, independently distributed trust roots, authenticated tenants and an independently retained checkpoint. Local keys and their password reside on the same machine. The local PostgreSQL and Redis configuration is for the isolated lab only.

Use a durable producer with reconciliation for restarts and multi-process routing before promising complete capture. Monitor queue failures and expired or incomplete incidents. Verify end-to-end intervention latency with real telephony separately. The synthetic tests do not establish live SIP header delivery, private audio or DTMF forwarding.
