---
id: "US-002"
title: "Reject forged or unsigned Twilio requests"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-001", "FR-002"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_ws_relay.py"]
epic: "call-screening"
---

# US-002: Reject forged or unsigned Twilio requests

## Story
As an **operator/deployer**, I want **all /twilio/* routes and the relay WebSocket to fail closed on bad signatures**, so that **an attacker cannot inject fake calls, SMS or relay sessions**.

## Acceptance Criteria
- [ ] AC-1: Given a POST to /twilio/* with a non-form content type, when it is received, then 415 is returned.
- [ ] AC-2: Given a form POST with a missing or invalid X-Twilio-Signature, when it is received, then 403 is returned and no handler runs.
- [ ] AC-3: Given a WebSocket upgrade with an invalid signature, when the upgrade arrives, then the connection is closed with 1008 before accept.
- [ ] AC-4: Given forged Host or X-Forwarded-* headers, when a signature is validated, then validation uses PUBLIC_BASE_URL only, not the forwarded headers.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | none | Given a POST to /twilio/* with a non-form content type, when it is received, then 415 is returned. |
| AC-2 | tests/test_ws_relay.py::test_signed_form | Given a form POST with a missing or invalid X-Twilio-Signature, when it is received, then 403 is returned and no handler runs. |
| AC-3 | tests/test_ws_relay.py::test_reject_unauthenticated_upgrade | Given a WebSocket upgrade with an invalid signature, when the upgrade arrives, then the connection is closed with 1008 before accept. |
| AC-4 | none | Given forged Host or X-Forwarded-* headers, when a signature is validated, then validation uses PUBLIC_BASE_URL only, not the forwarded headers. |
