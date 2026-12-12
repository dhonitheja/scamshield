---
id: "ADR-010"
title: "Twilio signature validation against PUBLIC_BASE_URL, forwarded headers ignored"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001"]
focus_track: "security"
evidence: "documented"
---

# ADR-010: Twilio signature validation against PUBLIC_BASE_URL, forwarded headers ignored

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Twilio signs the exact public URL. Behind a TLS terminator, request URLs differ from what Twilio signed, and `X-Forwarded-*` headers are attacker-controllable. `config.py:5-16` (`public_origin`, `relay_url`), `security.py:41-61` (`require_twilio_form`, `valid_ws_signature`).

## Decision
We will validate HMAC over `PUBLIC_BASE_URL` (must be a public HTTPS origin) + path + query + form fields, ignore forwarded headers, and validate the WebSocket signature before `accept`. A bad or missing `PUBLIC_BASE_URL` fails startup/validation, not open.

## Consequences
- Positive: spoofed or proxied requests cannot pass; works behind ngrok/TLS terminators.
- Negative: `PUBLIC_BASE_URL` must be exactly what Twilio is configured with; a mismatch rejects all webhooks; missing `PUBLIC_BASE_URL` still surfaces as a 500 in places (the SMS channel's missing phone env returns 403 since PLAN-004).
