---
id: "ADR-009"
title: "Dashboard SSE over a Redis stream with fetch and Bearer auth"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001", "NFR-004", "NFR-008"]
evidence: "documented"
---

# ADR-009: Dashboard SSE over a Redis stream with fetch and Bearer auth

## Status
Accepted
(retroactive record of a decision already embodied in the code)

## Context
The caregiver dashboard needs live updates from any worker. Native `EventSource` cannot send an Authorization header. `dashboard_api.py:29-60` (`publish_call`, `stream_events`, `/events`), `dashboard/app/page.js:85-86`.

## Decision
We will publish redacted events with `XADD scamshield:dashboard:events` (approximate `maxlen=2000`, shared by all calls) and serve them as SSE with a 15 s `XREAD` block and `: heartbeat` comments; the client uses `fetch` with `Authorization: Bearer` and `Last-Event-ID` for resume. The Next.js rewrite keeps the browser same-origin (no CORS).

## Consequences
- Positive: works across workers; the token never appears in a URL; resume after disconnect.
- Negative: one global stream, so a burst of calls can evict events before a slow client resumes; the 15 s block constrains any Redis `socket_timeout` (see ADR-016); hand-rolled SSE parsing in the client. FR-014 publishing needs `publish_call`/`STREAM` moved to a neutral module (ADR-013).
