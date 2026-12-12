---
id: "FR-001"
title: "Signed voice webhook returns ConversationRelay TwiML"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/twilio_webhooks.py:18-23", "backend/app/security.py:41-49", "backend/app/config.py:5-16", "backend/app/main.py"]
test_files: ["tests/test_ws_relay.py::test_signed_form"]
depends_on: []
implements: ["US-001", "US-002"]
spec_refs: ["IDEA.md §4 (recording off, signed webhooks)"]
---

# FR-001: Signed voice webhook returns ConversationRelay TwiML

## Description
`POST /twilio/voice` answers an inbound call with TwiML that connects the call to the ConversationRelay WebSocket. Every `/twilio/*` route is guarded by a router-level Twilio signature check.

## Requirements

### FR-001.1: ConversationRelay TwiML
The endpoint SHALL return `application/xml` containing `<Connect><ConversationRelay url="wss://<PUBLIC_BASE_URL host>/ws/relay" interruptible="speech"/>`.

**Acceptance Criteria:**
- AC-1: A signed POST returns 200 and `Connect/ConversationRelay@url` equals `relay_url()`.
- AC-2: `interruptible` equals `speech`.

### FR-001.2: Recording stays off
The TwiML SHALL NOT contain any recording element or attribute.

**Acceptance Criteria:**
- AC-1: The response has no `<Record>` element (`xml.find(".//Record") is None`).

### FR-001.3: Signature validation
The router SHALL validate `X-Twilio-Signature` over `PUBLIC_BASE_URL + raw path + query` and the form fields, and SHALL fail closed.

**Acceptance Criteria:**
- AC-1: Missing signature, wrong query string, or altered form fields returns 403.
- AC-2: Unset `TWILIO_AUTH_TOKEN` returns 403 for all requests.
- AC-3: A non-`application/x-www-form-urlencoded` content type returns 415.

### FR-001.4: Origin derived from configuration only
URLs SHALL derive from `PUBLIC_BASE_URL` (HTTPS origin, no path/query/userinfo); forwarded host headers SHALL be ignored.

**Acceptance Criteria:**
- AC-1: A `PUBLIC_BASE_URL` that is not an HTTPS origin raises `ValueError`.
- AC-2: The relay URL scheme is `wss` regardless of request headers.

### FR-001.5: Caller identity not trusted
The endpoint SHALL NOT use `From` to alter routing or grant authority.

**Acceptance Criteria:**
- AC-1: The TwiML is identical for any `From` value (no allowlist branch in `voice()`).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-001.1 | tests/test_ws_relay.py::test_signed_form | twilio_webhooks.py:18-23 |
| FR-001.2 | tests/test_ws_relay.py::test_signed_form | twilio_webhooks.py:19-22 |
| FR-001.3 | tests/test_ws_relay.py::test_signed_form (415/unset-token paths untested) | security.py:41-49 |
| FR-001.4 | none (untested) | config.py:5-16 |
| FR-001.5 | none (by construction) | twilio_webhooks.py:18 |
