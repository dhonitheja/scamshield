---
id: "CS-001"
title: "config: public origin and relay URL"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["backend/app/config.py"]
satisfies_fr: ["FR-001", "FR-002"]
satisfies_nfr: ["NFR-001"]
constrained_by_adrs: ["ADR-010"]
---

# CS-001: config

## Description
Single source of the Twilio-facing origin. Every URL used in TwiML and in signature validation derives from `PUBLIC_BASE_URL`. Forwarded host headers are never consulted (ADR-010). Leaf module: imports only `os` and `urllib.parse`.

## Public Interface
- `public_origin() -> str` (`config.py:5-12`): reads `os.environ["PUBLIC_BASE_URL"]`, strips trailing `/`, raises `ValueError("PUBLIC_BASE_URL must be a public HTTPS origin")` unless scheme is `https`, host is present, and there is no userinfo, path, query or fragment. A missing variable raises `KeyError`.
- `relay_url() -> str` (`config.py:15-16`): `"wss://" + host + "/ws/relay"`.

## Invariants
- Output is always an `https://host[:port]` origin with no trailing slash.
- No request object is read, so a spoofed `Host` or `X-Forwarded-*` header cannot change the result.
- The relay path `/ws/relay` is hard-coded here and must equal the route in CS-005 (`ws_relay.py:131`).

## Internal Data Structures
None. Pure functions over the environment.

## Key Algorithms
Origin validation via `urlsplit`; reject on any extra component.

## Component Interactions
- Called by CS-002 `require_twilio_form` (`security.py:41`) and `valid_ws_signature` (`security.py:52`) to rebuild the signed URL.
- Called by CS-006 `voice()` (`twilio_webhooks.py:22`) to emit the `<ConversationRelay url=...>` attribute.

## Planned changes
- NFR-006 / ADR-017: a misconfigured origin currently surfaces as a 500 from the dependency. `/readyz` MAY report configuration validity (flagged, not required by NFR-006).
- `.env.example` (ADR-018) lists `PUBLIC_BASE_URL`.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-001 (TwiML URL) | `config.py:15-16`, used at `twilio_webhooks.py:22` |
| FR-002 (signed upgrade) | `config.py:5-16` via `security.py:52` |
| NFR-001 (forwarded headers ignored) | `config.py:5-12` |
