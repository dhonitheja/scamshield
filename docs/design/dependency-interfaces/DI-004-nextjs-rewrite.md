---
id: "DI-004"
title: "Next.js: dashboard framework and API rewrite to the backend"
type: "dependency-interface"
status: "approved"
version: "1.0"
created: "2026-12-11"
author: "component-spec-author-agent"
package: "next"
version_constraint: "16.5.1"
satisfies_fr: ["FR-012", "FR-013"]
satisfies_nfr: ["NFR-001", "NFR-008"]
constrained_by_adrs: ["ADR-009", "ADR-006", "ADR-018"]
---

# DI-004: Next.js (with react 19.3.1 and react-dom 19.3.1, pinned exactly)

## Purpose
Hosts the caregiver UI (`dashboard/app/page.js`, `layout.js`, `globals.css`) and proxies the backend API so the browser is same-origin. `react` and `react-dom` (`dashboard/package.json`) are used only through `useState`, `useEffect`, `useRef` and JSX; no separate interface document is needed.

## Interfaces Used
- App Router file conventions: `app/layout.js`, `app/page.js` (client component, `"use client"`).
- `next.config.mjs`: `async rewrites()` returns `[{ source: "/api/:path*", destination: apiOrigin + "/api/:path*" }]`, where `apiOrigin = new URL(process.env.BACKEND_ORIGIN || "http://127.0.0.1:8000").origin` (origin only, so any path in the variable is dropped).
- Scripts: `next dev`, `next build`, `next start` (port 3000).

## Data Exchanged
Browser to Next to backend, unchanged: `GET /api/events` (SSE, `Authorization: Bearer`, `Last-Event-ID`), `POST /api/calls/{sid}/{token|transfer|hangup|rose}` (JSON). The rewrite forwards headers and streams the response body; the SSE route sets `Cache-Control: no-store` and `X-Accel-Buffering: no`. The bearer token comes from the user, held in memory, and is never read by Next server code.

## Constraints
- The rewrite is a proxy, so reconnection and heartbeat behavior (15 s) are the backend's. Any intermediary must not buffer or time out below 15 s.
- No CORS is configured on the backend; keep the dashboard on the same origin as `/api`.
- Rewrites apply at server start and at build time; `BACKEND_ORIGIN` must be set where `next start` runs.

## Why This Dependency
It provides the SPA host, build and a same-origin proxy in one config. To replace: any static host plus a reverse proxy that forwards `/api/*` unbuffered (nginx `proxy_buffering off`), and a bundler for `page.js`. `page.js` has no Next-specific API besides `"use client"`, so porting is low effort. Node version and `npm ci && npm run build` are enforced in CI (ADR-018, NFR-008).
