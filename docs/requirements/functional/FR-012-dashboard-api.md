---
id: "FR-012"
title: "Authenticated SSE event stream and single-use action endpoints"
type: "functional"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/dashboard_api.py", "backend/app/security.py:25-31"]
test_files: ["tests/test_dashboard_api.py", "tests/test_resource_bounds.py", "tests/test_adversarial.py::test_private_caller_data_redacted_through_relay_alert_and_replay"]
depends_on: ["FR-006", "FR-007", "FR-010", "FR-011"]
implements: ["US-012", "US-013", "US-014", "US-017"]
spec_refs: ["IDEA.md §4 (redact before SSE; authenticated caregiver controls)"]
---

# FR-012: Dashboard API

## Description
`/api/*` exposes a replayable redacted event stream and caregiver controls, all behind a router-level bearer check.

## Requirements

### FR-012.1: Fail-closed bearer auth
Every `/api/*` route SHALL require `Authorization: Bearer <DASHBOARD_TOKEN>` compared in constant time; unset token or any mismatch SHALL return 401 with `WWW-Authenticate: Bearer`.

**Acceptance Criteria:**
- AC-1: Unauthenticated calls to every route and method return 401 before any action.
- AC-2: Unset `DASHBOARD_TOKEN` returns 401 even with a header.

### FR-012.2: Event publication
`publish_call` SHALL `XADD` to `scamshield:dashboard:events` (maxlen 2000) a JSON payload with callSid, state, turn_id, current/peak risk, rose_active, and optionally redacted transcript text and redacted evidence quotes.

**Acceptance Criteria:**
- AC-1: Transcript and quote text are `redact()`ed before storage.
- AC-2: The stream never exceeds ~2000 entries.

### FR-012.3: SSE stream
`GET /api/events` SHALL stream `id/event: call/data` frames from the cursor in `Last-Event-ID` (default `0-0`, must match `[0-9]{1,19}-[0-9]{1,19}` else 400), emit `: heartbeat` every 15 s idle, and send `Cache-Control: no-store`.

**Acceptance Criteria:**
- AC-1: Reconnect with the last id yields only newer events.
- AC-2: Invalid cursor returns 400.
- AC-3: Idle stream emits a heartbeat comment.

### FR-012.4: Single-use action credentials
`POST /api/calls/{sid}/token` with `{action: transfer|hangup}` SHALL return a `no-store` token (transfer: FR-007 approval; hangup: random token stored hashed with SID, TTL = approval TTL). `/transfer` and `/hangup` SHALL consume it exactly once and return 204.

**Acceptance Criteria:**
- AC-1: Hangup token replay or use on another call returns 409.
- AC-2: Hangup token cannot be issued for a closed call (409).
- AC-3: Transfer token issuance on an ineligible call returns 409.
- AC-4: Transfer token issuance publishes the AWAITING_APPROVAL snapshot; `transfer_call` publishes APPROVED_TRANSFER after a successful update, or the reverted state after a failed one (PLAN-010), so the dashboard follows REST actions without waiting for relay activity.

### FR-012.5: Rose control
`POST /api/calls/{sid}/rose {enabled: bool}` (strict bool) SHALL call `set_rose`, publish the snapshot, and return 204.

**Acceptance Criteria:**
- AC-1: Ineligible call returns 409; non-bool body returns 422.

### FR-012.6: Error mapping
`KeyError` SHALL map to 404, `ValueError` to 409; `StateContention` (NFR-004.8) to 503 with `Retry-After: 1` (nothing committed; the client may retry); other errors surface as 500. Credential length SHALL be 1-128.

**Acceptance Criteria:**
- AC-1: Unknown SID returns 404.
- AC-2: State contention returns 503 with `Retry-After: 1` on token, transfer and rose actions (`test_resource_bounds.py::test_dashboard_contention_returns_503`). A hangup under contention still sends the Twilio hangup and returns 204 (FR-010.3 AC-2).

The shared Redis pool is owned by the lifespan (NFR-004.4); `get_machine` calls `machine.aclose()`, a no-op on the shared client. The dashboard transfer happy path (204, Dial to the senior number) is covered by tests/test_adversarial.py::test_claimed_family_caller_id_cannot_approve_either_call.

## Traceability
| Sub-req | Test file | Source reference |
|---------|-----------|-----------------|
| FR-012.1 | tests/test_dashboard_api.py::test_dashboard_auth_precedes_actions; ::test_auth_fails_closed_and_cursor_validation | security.py:25-31; dashboard_api.py:15 |
| FR-012.2 | tests/test_dashboard_api.py::test_redacted_stream_and_resume | dashboard_api.py:29-42 |
| FR-012.3 | tests/test_dashboard_api.py::test_redacted_stream_and_resume (AC-1; calls stream_events directly); AC-3 (15 s heartbeat) and no-store header: none | dashboard_api.py:45-65 |
| FR-012.4 | tests/test_dashboard_api.py::test_hangup_bound_and_single_use (AC-1); AC-3 (409 when ineligible): none, test_transfer_checks_eligible_state only checks 404 for an unknown call | dashboard_api.py:90-124 |
| FR-012.5 | tests/test_dashboard_api.py::test_rose_control_and_rejection | dashboard_api.py:126-131 |
| FR-012.6 | tests/test_dashboard_api.py | dashboard_api.py:80-87 |
