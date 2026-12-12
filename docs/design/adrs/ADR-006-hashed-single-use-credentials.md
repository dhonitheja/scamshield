---
id: "ADR-006"
title: "Credentials stored only as SHA-256 digests, TTL-bound and single-use"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001", "NFR-002"]
focus_track: "security"
evidence: "documented"
---

# ADR-006: Credentials stored only as SHA-256 digests, TTL-bound and single-use

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
Transfer approvals, SMS codes and dashboard hangup tokens are bearer credentials. Caller ID is spoofable. `state_machine.py:53-55` (TTL 1-300 s, default 120), `:187-218` (`issue_approval`, `approve_transfer` with `authenticated=True` required), `dashboard_api.py:90-93` (`hangup_key`), `twilio_webhooks.py:51-52` (`code_key`).

## Decision
We will store only SHA-256 digests of approval tokens, SMS codes and hangup tokens, each with a TTL, and consume them once (HANGUP codes via GETDEL before the Twilio call). Caller ID confers no authority; redemption requires an authenticated channel. New evidence or a risk rise revokes outstanding approval.

## Consequences
- Positive: a Redis read does not reveal a usable credential; replay and expiry are handled by Redis TTL.
- Negative: because the credential is consumed before the Twilio call, a Twilio failure leaves it spent with no compensation today (the caregiver must request a new one); ADR-014 (accepted, planned) documents and bounds this.
