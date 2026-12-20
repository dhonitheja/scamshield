# ADR-021: Telephony trust signals

Status: Accepted (2026-12-19). Requirement: FR-016.

## Context
Caller ID is spoofable, so it never grants authority. STIR/SHAKEN attestation and line type still carry weak evidence. Twilio facts, checked 2026-12-19:
- `StirVerstat` is sent on the voice webhook only when the inbound call carries SHAKEN PASSporT identity headers, and is deployed in the US and France. Values: `TN-Validation-Passed-{A,B,C}`, `TN-Validation-Failed-{A,B,C}`, `No-TN-Validation`, `TN-Validation-Failed`, `NULL`, and `-Diverted` / `-Passthrough` variants of passed and failed. https://www.twilio.com/docs/voice/trusted-calling-with-shakenstir
- Lookup v2 `fields=line_type_intelligence` returns `type` including `nonFixedVoip`; worldwide. Price not stated on the page; check pricing before enabling. https://www.twilio.com/docs/lookup/v2-api/line-type-intelligence
- Caller Name is US-only (CNAM), billed per request even with no data; `fields=caller_name` returns `{caller_name, caller_type: BUSINESS|CONSUMER|null, error_code}`; requesting several fields in one call is not documented on that page (re-checked 2026-12-20). https://www.twilio.com/docs/lookup/v2-api/caller-name

## Decision
- STIR failed or missing: +15. VoIP non-fixed: +10. Both are fixed code constants in the deterministic scorer, never model output.
- Lookup is opt-in (`LOOKUP_ENABLED=1`), runs as a background task, 3 s timeout, 1 h cache keyed by SHA-256 of the number. Failure adds nothing.
- Caller name (+10 mismatch), amended 2026-12-20: the comparison target is the name the caller states, matched by code on explicit phrases only (no model change, `POLICY_VERSION` unchanged). The paid lookup runs only after such a claim, once per call, `+1` numbers only, as its own request (line type is untouched). Mismatch = CNAM personal name sharing no word with the claim. The cache stores unsalted SHA-256 digests of name words: a name dictionary could reverse them, accepted for a 1 h cache that otherwise keeps plain names out of Redis.

## STRIDE
- Spoofing: attacker can forge attestation only through a carrier that signs it; weights are low and never confer authority.
- Tampering: `StirVerstat` is regex-validated before entering TwiML; webhook is signature-checked.
- Repudiation: signal changes publish a snapshot to the dashboard stream.
- Information disclosure: numbers are hashed in the cache key; logs carry error class only.
- Denial of service: 3 s bound; Lookup cost bounded by the per-number cache and the opt-in flag. Failure never blocks the call.
- Elevation: no signal can approve, transfer or end a call.
