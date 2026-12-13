---
id: "ADR-017"
title: "Structured JSON logs and health endpoints"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-006", "NFR-002"]
evidence: "implemented"
---

# ADR-017: Structured JSON logs and health endpoints

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11). Implemented in PLAN-006 (`logging_setup.py`, `main.py` `healthz`/`readyz`). As built: fields are `event` plus key=value pairs parsed from the log message, then `ts`, `level`, `logger`; uvicorn access logs stay plaintext (run with `--no-access-log`). Known gaps are listed in NFR-006.

## Context
NFR-006: the service has no structured logging or health endpoints, and errors are swallowed (for example `deliver_alert`). Logs must not become a new privacy leak (NFR-002).

## Decision
We will emit JSON-lines logs through a small stdlib `logging.Formatter` (no new dependency) with fields `ts`, `level`, `event`, `call_ref` (first 8 hex of the SID hash), `error_class`. We will never log caller text, quotes, phone numbers or tokens, nor whole Twilio/Anthropic exception messages. We will add `GET /healthz` (liveness) and `GET /readyz` (Redis PING with 1 s timeout, 503 on failure), mounted directly on the app, outside `/twilio` and `/api`.

NFR-006 item 3 (a defined metric set with alert thresholds) is DEFERRED, not addressed by this ADR: no metrics sink (Prometheus, StatsD, OpenTelemetry collector) has been chosen, so any metric definition would be speculative. Revisit when a sink is selected.

## Alternatives considered
- structlog/OpenTelemetry: richer but a new dependency; rejected for now.
- Log exception messages: Twilio/Anthropic messages can echo request content; rejected.

## Consequences
- Positive: operable service; swallowed errors become visible without leaking data; probes work without auth.
- Negative: health routes are unauthenticated (they reveal only up/down); `call_ref` is a truncated hash, correlation across systems needs the SID hash; a 1 s PING can flap readiness under load.
