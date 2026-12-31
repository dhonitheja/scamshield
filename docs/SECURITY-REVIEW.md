# ScamShield offline security review

Scope includes application request handling, Twilio and Guardian Whisper entry points, dashboard and Cognito sessions, evidence capture and verification, signing custody, Compose configuration and local recovery. This is an internal review of the working tree based on 989b8dc. It does not authorize production traffic.

## Changes and operating requirements

- API validation now returns a generic error without reflecting submitted values. Ambiguous security headers are rejected. POST, PUT and PATCH bodies are limited to 16 KiB or 64 KiB for Twilio, including streamed bodies. Configure the ingress to enforce read deadlines, connection limits and trusted proxy handling as well.
- Login attempts have a shared limit of ten per normalized account and pool per 60 seconds. Redis stores a keyed digest in the counter name. This requires Redis supporting conditional EXPIRE NX. Monitor 429s and Redis health. Account throttling may temporarily affect a legitimate user. Keep upstream IP throttling enabled.
- Replacing challenges, establishing sessions and signing out clear superseded state associated with the browser cookies. Use account-wide revocation when other devices are at risk.
- Dashboard responses restrict framing, device permissions, content sniffing and referrer disclosure.
- The vault reader rejects ambiguous or weak bearer configuration. The worker verifies ownership and signatures before accepting a duplicate. Investigate repeated failures using incident identifiers and custody records without logging evidence contents.
- Production queue and database connections require authenticated TLS and verified database identity. Configure [KMS clients](VAULT-KMS.md) before rollout. Keep the software signing lab in development only. The recovery fixture creates its temporary trust file exclusively with owner-only permissions.

## Offline results

- 536 backend tests passed at 91.95% coverage. Ruff checks, formatting and configured mypy checks passed. Two dependency warnings concern deprecated DSA types in local OpenSSL bindings.
- 19 dashboard tests, lint, type checking, production build and a separate local Next.js proxy sign-in drill with stubbed Cognito passed.
- Synthetic Compose resolution confirmed separate client environment files, CA mounts and private data network selection. The local signing drill passed initialization, rotation and revocation.
- [Recovery drills](MANAGED-RECOVERY.md) restored one synthetic record with matching bytes, both signatures, owner isolation, expiry and purge. Logical restore and verification took 5 seconds. Point-in-time startup and verification took 9 seconds. These measurements exclude preparation and do not predict production recovery times.
- Bandit reported no medium or high findings in the backend. Three script findings remain visible for review. B103 covers group traversal of the isolated custody socket directory. B314 parses XML from the local media fixture and must stay restricted to controlled input. B303 implements the authenticator test protocol in the staging harness. None of these scripts should serve public requests.
- A limited tracked-file pattern search found no matching AWS access key IDs, common GitHub tokens or private key headers. This search does not cover every credential format, personal information or repository history.

## Before release

Run current dependency, image and full-history secret scans in approved CI. Obtain independent security review. In isolated staging verify real Cognito MFA and revocation, private network restrictions, TLS trust, KMS permissions and audit events, managed failover, representative-volume recovery, alert delivery and rollback. Preserve the call pause pending explicit authorization for carrier tests. Confirm the caller handoff after the senior presses 9 before enabling live Guardian Whisper.
