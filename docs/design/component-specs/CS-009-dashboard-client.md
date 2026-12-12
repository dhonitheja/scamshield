---
id: "CS-009"
title: "dashboard client: Next.js caregiver UI and API rewrite"
type: "component-spec"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["dashboard/app/page.js", "dashboard/app/layout.js", "dashboard/app/globals.css", "dashboard/next.config.mjs"]
satisfies_fr: ["FR-013", "FR-012", "FR-011"]
satisfies_nfr: ["NFR-001", "NFR-002", "NFR-008"]
constrained_by_adrs: ["ADR-009", "ADR-006", "ADR-011", "ADR-012"]
---

# CS-009: dashboard client

## Description
One client component (`page.js`, `"use client"`) with a token login, a live call list and per-call controls. `next.config.mjs` rewrites `/api/:path*` to `BACKEND_ORIGIN` (default `http://127.0.0.1:8000`, `new URL(...).origin`), so the browser is same-origin and the backend needs no CORS.

## Public Interface
- `export default function Dashboard()` (`page.js:54`).
- `readStream(response, onEvent)` (`:30-52`): parses SSE frames from `fetch` body (`event: call`, `data:`, `id:`).
- `receive(previous, event, id)` (`:20`): merges events per `callSid`, keeps the last 200 transcript turns.
- `control(action)` (`:117`): `rose` posts `{enabled: !call.rose_active}`; `transfer` and `hangup` first `POST /api/calls/{sid}/token` then `POST /api/calls/{sid}/{action}` with the returned token.
- Helpers `terminal(call)` (`:5`), `band(risk)` (`:7`).

## Invariants
- Uses `fetch` with `Authorization: Bearer` because `EventSource` cannot send headers (ADR-009). Reconnects after 2 s, resuming with `Last-Event-ID` set to the last cursor.
- 401 from any call signs the user out and clears state. The token lives only in React state, never in storage.
- Controls are disabled when terminal, busy, or not Live. Transfer is disabled at `peak_risk >= 70`; Rose is enabled only at `peak_risk >= 70` (mirrors CS-004).
- Only redacted text arrives (ADR-011).

## Internal Data Structures
`calls: {callSid -> event + turns[] + evidence[]}`, `selected`, `connection`, `operation` ref (AbortController).

## Planned changes
- **FR-015 (ADR-012).** After FR-015 the Rose button logic goes stale: a contained call is disconnected after the delay, so Rose must be started within the window. Option B was chosen (no `disconnect_at` in the payload, so no countdown): planned change is a static notice beside the Rose button that the call ends after about 45 s unless Rose is started; keep the button enabled while `peak_risk >= 70` and not terminal (not yet implemented in `page.js`). Either way `terminal(call)` already disables controls once `MESSAGE_CLOSED` arrives.
- **FR-014.** The status callback publishes MESSAGE_CLOSED events, so a call ended by the provider turns terminal in the UI with no client change.
- NFR-008: Next 16.5.1 / React 19.3.1 pinned exact; Node version recorded in CI (ADR-018, `npm ci && npm run build`).
- Open (not a requirement): the dashboard has no lint or tests.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-013 | `page.js:54-196` |
| FR-012 client | `page.js:30-52`, `:78-115` |
| FR-011 control | `page.js:117-147` |
| NFR-001 (token only in memory) | `page.js:55-76` |
