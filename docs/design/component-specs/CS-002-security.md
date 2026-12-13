---
id: "CS-002"
title: "security: signatures, dashboard auth, redaction"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/security.py"]
satisfies_fr: ["FR-001", "FR-002", "FR-012", "FR-014"]
satisfies_nfr: ["NFR-001", "NFR-002"]
constrained_by_adrs: ["ADR-010", "ADR-011", "ADR-015", "ADR-017"]
---

# CS-002: security

## Description
Trust-boundary checks and PII masking. It contains the Twilio form-signature dependency, the WebSocket upgrade signature check, the dashboard bearer check (fail-closed) and `redact()`.

## Public Interface
- `redact(text: str) -> str` (`security.py:21`): masks emails first, then digit runs and phone formats, with `[redacted]`. Patterns at `security.py:14-18` (`_SENSITIVE_NUMBER`, `_EMAIL`).
- `require_dashboard(request: Request) -> None` (`security.py:25`): raises `HTTPException(401, headers={"WWW-Authenticate": "Bearer"})` unless `DASHBOARD_TOKEN` is set, the scheme is `bearer`, and `hmac.compare_digest` matches.
- `async require_twilio_form(request: Request) -> None` (`security.py:41`): 415 if content-type is not `application/x-www-form-urlencoded`; rebuilds `public_origin() + raw_path + ?query`; 403 if the HMAC fails.
- `valid_ws_signature(ws: WebSocket) -> bool` (`security.py:52`): tries `wss` and `https` schemes, with and without trailing slash, against `relay_url()` plus the query string.
- `_valid(url, fields, signature) -> bool` (`security.py:34`): False when `TWILIO_AUTH_TOKEN` or the signature is missing; otherwise `RequestValidator(token).validate`.

## Invariants
- Missing token or signature always yields rejection (fail closed).
- `redact` is idempotent: `[redacted]` contains no digits, so a second pass is a no-op. ADR-015 relies on this.
- Dashboard auth uses constant-time comparison.
- Caller ID is never read here and confers no authority.

## Internal Data Structures
Two compiled regexes. No state.

## Key Algorithms
Signature rebuild using only the configured origin (ADR-010). The WS check enumerates four candidate URLs because Twilio can sign either scheme.

## Component Interactions
- Depends on CS-001. Used as a router dependency by CS-006 (`twilio_webhooks.py:15`) and CS-007 (`dashboard_api.py:17`), and called by CS-005 (`ws_relay.py:133`, `:231`).

## Planned changes
- ADR-015 / NFR-002.6: no change to `redact` itself. The new caller is `ws_relay.py` `relay` (CS-005; implemented in PLAN-002). The classifier prompt (CS-003) now notes that `[redacted]` marks masked values.
- NFR-002.7 (open): extra PII classes (names, addresses) would extend `_SENSITIVE_NUMBER`; keep it idempotent.
- ADR-017 / NFR-006 (implemented, PLAN-006): signature rejections (`403`, WS `1008`) are logged as `event=signature_rejected channel=form` in `require_twilio_form` and `channel=ws` in the CS-005 reject branch, with no URL query, body or header values.
- Urgent SMS redaction (PLAN-008, implemented): `redact` is unchanged; callers now collapse whitespace first (CS-005 `clean_prompt`, CS-006 `notify_risk`) so the `[ .-]?` separator rule sees single spaces. Covered by `test_alert_sms_bodies_never_carry_caller_pii`. Known gaps: comma/slash-separated and spoken digits.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-001.3 / FR-014.1 signed webhook | `security.py:41-49` |
| FR-002 signed upgrade | `security.py:52-61` |
| FR-012 fail-closed bearer | `security.py:25-31` |
| NFR-001 | `security.py:25-61` |
| NFR-002.1 redaction | `security.py:14-22` |
