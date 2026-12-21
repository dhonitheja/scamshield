---
id: "FR-020"
title: "Quantum Evidence Vault"
type: "functional"
priority: "P2"
status: "proposed"
implementation_status: "synthetic lab implemented and tested, real capture gated"
version: "1.0"
depends_on: ["FR-019"]
spec_refs: ["IDEA.md §6", "IDEA.md §7"]
---

# FR-020 — Quantum Evidence Vault

See [the lab guide and remaining release gates](../../QUANTUM-VAULT.md) for the tested scope.

A caregiver can export a redacted incident and independently check whether it matches the record ScamShield signed. **Verified** describes integrity since signing. The signature cannot establish caller identity, transcript accuracy, fraud, consent or a trusted time of occurrence.

## 1. Release order and isolation

1. Prioritize [Guardian Whisper](FR-019-whisper-bridge.md). Record the [live spike](../../design/adrs/ADR-020-coach-leg-spike.md) outcome or the selected fallback. A cold transfer produces no live whisper evidence.
2. Run a synthetic compatibility test on the supported Python and Linux container versions. Use maintained libraries for [ML-DSA-65](https://csrc.nist.gov/pubs/fips/204/final) and [Ed25519](https://www.rfc-editor.org/rfc/rfc8032.html). Record pinned versions, licenses, supported platforms, test vectors and independent verification results before selecting a provider. No custom signature implementation or claim of module certification.
3. Default `EVIDENCE_VAULT_ENABLED` to off. When off, require no signing keys, evidence database or worker. Allow synthetic fixtures before real-call capture. Require an approved capture policy, retention period and access controls before enabling real data.
4. Keep Redis responsible for live state. Publish only sanitized events to a bounded queue without awaiting signing, database writes or retries on the voice path. A separate worker writes to PostgreSQL. Never give the worker, model or verifier call-control permissions. Preserve existing dashboard SSE and phone flows.

## 2. What the incident records

Use a random incident ID, a schema version, consecutive sequence numbers starting at 1, UTC event times, a source, a type and a typed payload. Reject unknown fields. Capture only the following evidence where available.

| Source | Allowed evidence |
|---|---|
| Screening | Redacted transcript excerpts, grounded suspicious quotes and their turn references |
| Telephony and kinship | Authentication categories, lookup outcome and independent verification status, including unknown |
| Policy | Rule version, reason codes, previous and resulting risk scores and states |
| Guardian Whisper | Template ID and observed outcome. A send request does not prove the senior heard audio. |
| Caregiver or senior | Actor role, decision, authorization outcome and provider result. Distinguish requested, accepted, failed and unconfirmed actions. |

Redact before enqueueing, hashing, logging or storage. Omit unsafe text and record an omission reason. Exclude audio, full transcripts, phone numbers, raw names, provider call IDs, safe words, challenge answers, credentials, SMS bodies and private keys. Test redaction with synthetic sensitive data. Keep call-to-incident mappings separate and short-lived.

## 3. Capture and sealing

- Assign sequence numbers at the source. Deduplicate retries by incident and sequence. Conflicting duplicates, queue overflow, missing events or missing closure must prevent a complete status. Reconcile against a terminal event count from the producer. Never infer completeness from a capped dashboard stream.
- Use append-only application permissions. Retry transient failures with bounded backoff. Expose incomplete or unavailable status on failure. Never delay intervention, silently discard a gap or substitute a single signature.
- Canonicalize UTF-8 JSON with [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html). Reject duplicate keys, floating point scores and unsupported versions. Include the previous digest in each event, starting with 64 zero hex characters. Compute SHA-256 over the canonical event and encode each digest as lowercase hex.
- After closure, sign the same canonical manifest bytes with both algorithms. Bind the purpose `ScamShield/evidence/v1`, incident ID, schema, event count, final digest, closure time, redaction policy version, completeness, algorithms and both key IDs. Store the two detached signatures separately. Allow one finalized manifest per incident. Never overwrite a signed record on retry.
- Keep signing keys outside the web process and database in a managed signing service or approved protected keystore. Scope keys to environment and operator. Rotate under a documented schedule and on compromise. Retain historical public keys and revocation metadata. Never trust a key solely because the export supplies it.

## 4. Verification, export and deletion

Authorize each view and export against the incident's owner. A shared dashboard token alone cannot establish ownership across households. Audit access without recording payloads. Encrypt stored data and backups. Restrict deletion to a separate retention role. Test expiry of events, exports, mappings and backups under the selected policy.

Export a versioned JSON bundle of ordered events, manifest and signatures. Provide an independent offline verifier using a separately trusted public-key registry. Require the expected incident ID, exact profile, valid event order, count, chain head, complete status and **both** valid signatures. Display per-signature results and the first identifiable inconsistency. Unknown or revoked keys, incomplete evidence and unavailable verification must never display Verified.

The signed count detects truncation when the original manifest is available. An entire missing bundle or replayed older valid bundle requires an independently retained receipt or checkpoint for detection. Without that control, disclose that freshness and completeness of the archive are unverified.

## 5. Demonstration and acceptance

Use synthetic incident SS-2027-0042. Verify the original, edit a copy of the verification-code request, rerun the real verifier and restore the original. Never mutate stored evidence. Show the result separately from live risk and identity status.

| Gate | Required result |
|---|---|
| Integrity | Reject 100% of defined mutations including edits, insertion, deletion, truncation, reorder, cross-incident substitution, altered manifest and either removed or corrupted signature |
| Interoperability | Verify known fixtures with an independent implementation, including canonical Unicode data and historical trusted keys after rotation |
| Privacy and authority | No seeded secrets in storage, exports or logs. Deny cross-household reads. Zero unauthorized AI actions. |
| Failure isolation | Exercise missing keys, unavailable database, worker restart, queue saturation and duplicate delivery. Call routing and intervention continue. |
| Performance targets | Dual signing p95 ≤20 ms, full verification p95 ≤10 ms, intervention under 2 s from relevant transcription and backend coverage ≥95% |

These are targets. Report fixture sizes, hardware, dependency versions, sample count, warm-up, p50 and p95. Include key-service latency in signing. Compare intervention latency with the vault disabled, enabled and unavailable. Report misses before claiming readiness.

Browser-signed approvals and acoustic analysis remain stretch work. Defer credential standards, provenance integration, post-quantum encryption and experimental liveness sources. Quantum hardware and quantum random-number services are outside scope.
