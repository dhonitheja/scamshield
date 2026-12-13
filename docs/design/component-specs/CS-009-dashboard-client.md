---
id: "CS-009"
title: "dashboard client: Next.js caregiver UI and API rewrite"
type: "component-spec"
status: "approved"
version: "1.2"
created: "2026-12-11"
author: "component-spec-author-agent"
source_files: ["dashboard/app/page.js", "dashboard/app/layout.js", "dashboard/app/globals.css", "dashboard/next.config.mjs"]
satisfies_fr: ["FR-013", "FR-012", "FR-011", "FR-015"]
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
- Controls are disabled when terminal, busy, or not Live. Transfer is disabled at `peak_risk >= 70`; Rose is enabled only at `peak_risk >= 70` (mirrors CS-004). While `peak_risk >= 70` and the call is not terminal, a static `p.hint[role=note]` after the controls fieldset says the call ends after about 45 seconds (default setting) unless Rose is started, or, when `rose_active`, that the Rose time limit ends it (PLAN-009).
- Only redacted text arrives (ADR-011).

## Internal Data Structures
`calls: {callSid -> event + turns[] + evidence[]}`, `selected`, `connection`, `operation` ref (AbortController).

## Planned changes
- **FR-015 (ADR-012).** After FR-015 the Rose button logic goes stale: a contained call is disconnected after the delay, so Rose must be started within the window. Option B was chosen (no `disconnect_at` in the payload, so no countdown): implemented in PLAN-009: a static notice after the controls fieldset says the call ends after about 45 seconds (default setting) unless Rose is started (swapped for the Rose time-limit text while `rose_active`); the Rose button was already enabled while `peak_risk >= 70` and not terminal and is unchanged. Known limit: the relay timer starts when it first sees CONTAINMENT, so the remaining time can be under 45 s; "about" covers this, and a countdown would need rejected option A. Either way `terminal(call)` already disables controls once `MESSAGE_CLOSED` arrives.
- **FR-014.** The status callback publishes MESSAGE_CLOSED events, so a call ended by the provider turns terminal in the UI with no client change.
- NFR-008: Next 16.5.1 / React 19.3.1 pinned exact; Node version recorded in CI (ADR-018, `npm ci && npm run build`).
- Tests exist (PLAN-010): `dashboard/tests` (vitest, jsdom, @testing-library/react, `npm test`, run in CI) cover the caregiver actions and `next.config.mjs`. Open (not a requirement): the dashboard has no lint.
- `next.config.mjs` sets `compress: false`: gzip buffers the proxied SSE stream, so browsers got no live updates. `control` maps 502 (transfer vs hangup) and 503 to specific messages.

## Traceability
| Requirement | Evidence |
|---|---|
| FR-013 | `page.js:54-196` |
| FR-012 client | `page.js:30-52`, `:78-115` |
| FR-011 control | `page.js:117-147` |
| NFR-001 (token only in memory) | `page.js:55-76` |
