---
id: "FR-013"
title: "Next.js caregiver dashboard"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["dashboard/app/page.js", "dashboard/next.config.mjs"]
test_files: ["dashboard/tests/caregiver-actions.test.jsx", "dashboard/tests/next-config.test.js"]
depends_on: ["FR-012"]
implements: ["US-012", "US-013"]
spec_refs: ["IDEA.md §4 (caregiver controls)"]
---

# FR-013: Caregiver dashboard UI

## Description
A single-page Next.js client listing live calls with risk meters, verified evidence, redacted transcript and caregiver controls. It has no automated tests or lint (gap, see NFR-007).

## Requirements

### FR-013.1: Sign-in with in-memory token
The UI SHALL ask for a caregiver token and hold it only in component state (no localStorage/cookies). A 401 SHALL sign the user out and clear call data.

**Acceptance Criteria:**
- AC-1: Reloading the page requires re-entering the token.
- AC-2: A 401 on stream or action returns to the sign-in screen with a message.

### FR-013.2: Live event stream
The UI SHALL read `/api/events` with `fetch` streaming and an `Authorization: Bearer` header, track the last event id, and reconnect after 2 s from that cursor.

**Acceptance Criteria:**
- AC-1: The connection badge shows Live / Reconnecting.
- AC-2: After a drop, the next request carries the last seen `Last-Event-ID`.

### FR-013.3: Call list and details
The UI SHALL list calls (newest first, active count excluding MESSAGE_CLOSED/APPROVED_TRANSFER) and show for the selected call: state badge, current and peak risk meters (0-100), verified evidence quotes with category and turn, and the redacted transcript (last 200 turns).

**Acceptance Criteria:**
- AC-1: Meters reflect `current_risk` and `peak_risk`.
- AC-2: Evidence shows quotes as received (already redacted per FR-012.2 AC-1).

### FR-013.4: Controls
The UI SHALL provide Approve transfer, Start/Stop Rose mode, and Hang up. Controls SHALL be disabled while an action is in flight, the call is terminal, or the stream is not Live; Approve transfer SHALL be disabled when `peak_risk >= 70` or no turn exists; Rose SHALL be enabled only when `peak_risk >= 70`. While `peak_risk >= 70` and the call is not terminal, the UI SHALL show a static notice that the call ends after the disconnect delay (default 45 s) unless Rose is started, or that the Rose time limit ends it while Rose is on (FR-015, PLAN-009).

**Acceptance Criteria:**
- AC-1: Transfer/hangup first request a token then post it; one operation at a time.
- AC-2: A 409 shows "This action is no longer available for this call."
- AC-3: A 502 shows a transfer-specific message (screening continues, try again) or a hangup-specific one (check the call before trying again); a 503 shows "The call service is busy. Try again in a moment."; a 401 signs the user out (`dashboard/tests/caregiver-actions.test.jsx`, PLAN-010).

### FR-013.5: Backend origin
The dashboard SHALL proxy `/api/*` to `BACKEND_ORIGIN` (default `http://127.0.0.1:8000`) via `next.config.mjs` rewrites.

**Acceptance Criteria:**
- AC-1: With `BACKEND_ORIGIN` unset, `/api/*` is rewritten to `http://127.0.0.1:8000`.
- AC-2: With `BACKEND_ORIGIN` set, that origin is used.
- AC-3: `compress: false` in `next.config.mjs`. Gzip buffers the proxied `/api/events` SSE stream, so browsers (which always accept gzip) got no live updates; found live and verified by A/B (`dashboard/tests/next-config.test.js`).

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-013.1 | none (dashboard tests cover controls and config only) | page.js:55-76,149-162 |
| FR-013.2 | none | page.js:30-52,78-115 |
| FR-013.3 | none | page.js:164-195 |
| FR-013.4 | dashboard/tests/caregiver-actions.test.jsx (7 tests: rejected token, transfer happy path with credential order and bearer, transfer 502 recovery, 409, 503, high-risk Rose and notice, hangup and 401 sign-out) | page.js:117-147,180-185 |
| FR-013.5 | dashboard/tests/next-config.test.js (compression off; rewrite defaults untested) | next.config.mjs |
