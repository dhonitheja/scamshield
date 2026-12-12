---
id: "US-014"
title: "Dashboard API fails closed on missing or wrong credentials"
type: "user-story"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-012"]
implements_nfr: ["NFR-001"]
test_files: ["tests/test_dashboard_api.py"]
epic: "dashboard"
---

# US-014: Dashboard API fails closed on missing or wrong credentials

## Story
As an **operator/deployer**, I want **/api/* to reject any request without the correct bearer token, including when none is configured**, so that **a misconfigured deployment never exposes calls or controls**.

## Acceptance Criteria
- [ ] AC-1: Given DASHBOARD_TOKEN is unset, when any /api request arrives, then 401 is returned.
- [ ] AC-2: Given an incorrect or missing Authorization header, when a request arrives, then 401 is returned (constant-time compare).

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_dashboard_api.py::test_auth_fails_closed_and_cursor_validation | Given DASHBOARD_TOKEN is unset, when any /api request arrives, then 401 is returned. |
| AC-2 | tests/test_dashboard_api.py::test_auth_fails_closed_and_cursor_validation | Given an incorrect or missing Authorization header, when a request arrives, then 401 is returned (constant-time compare). |
