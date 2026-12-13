---
id: "US-012"
title: "Watch live calls on the caregiver dashboard"
type: "user-story"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "family caregiver"
implements_fr: ["FR-012", "FR-013"]
implements_nfr: ["NFR-002", "NFR-008"]
test_files: ["tests/test_dashboard_api.py"]
epic: "dashboard"
---

# US-012: Watch live calls on the caregiver dashboard

## Story
As a **family caregiver**, I want **to see live calls, risk meters, redacted evidence and transcript**, so that **I understand what is happening on a call at a glance**.

## Acceptance Criteria
- [ ] AC-1: Given a valid Bearer DASHBOARD_TOKEN, when GET /api/events is opened, then an SSE stream with no-store caching and 15 s heartbeats is returned.
- [ ] AC-2: Given the connection drops, when the UI reconnects after 2 s, then it resumes from the cursor using Last-Event-ID without missing events.
- [ ] AC-3: Given events are published, when they reach the stream, then transcript and evidence are redacted before XADD to the capped (2000) Redis stream.
- [ ] AC-4: Given the token is entered in the UI, when the page is reloaded, then the token is not persisted (memory only).

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | none | Given a valid Bearer DASHBOARD_TOKEN, when GET /api/events is opened, then an SSE stream with no-store caching and 15 s heartbeats is returned. Note: no-store header and 15 s heartbeat are untested. |
| AC-2 | tests/test_dashboard_api.py::test_redacted_stream_and_resume | Given the connection drops, when the UI reconnects after 2 s, then it resumes from the cursor using Last-Event-ID without missing events. |
| AC-3 | tests/test_dashboard_api.py::test_redacted_stream_and_resume | Given events are published, when they reach the stream, then transcript and evidence are redacted before XADD to the capped (2000) Redis stream. |
| AC-4 | none (UI untested) | Given the token is entered in the UI, when the page is reloaded, then the token is not persisted (memory only). |
