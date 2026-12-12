---
id: "US-018"
title: "Reconcile call state from Twilio status callbacks"
type: "user-story"
priority: "P2"
status: "accepted"
implementation_status: "planned"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-014"]
implements_nfr: ["NFR-004"]
test_files: []
epic: "resilience"
---

# US-018: Reconcile call state from Twilio status callbacks

## Story
As an **operator/deployer**, I want **Twilio's call status callback to close state when a call ends or fails**, so that **state, dashboards and alerts do not show ghost calls after hangups outside the app**.

## Acceptance Criteria
- [ ] AC-1: Given a signed /twilio/status callback with a terminal CallStatus, when it is received, then the call state is marked closed and the dashboard is updated (currently a 204 no-op).

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | none | Given a signed /twilio/status callback with a terminal CallStatus, when it is received, then the call state is marked closed and the dashboard is updated (currently a 204 no-op). |
