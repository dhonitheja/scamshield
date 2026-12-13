---
id: "US-019"
title: "Operate a bounded, observable service"
type: "user-story"
priority: "P2"
status: "accepted"
implementation_status: "implemented"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
persona: "operator/deployer"
implements_fr: ["FR-006"]
implements_nfr: ["NFR-004", "NFR-006", "NFR-007", "NFR-008"]
test_files: ["tests/test_resource_bounds.py", "tests/test_state_machine.py", "tests/test_observability.py", "tests/test_env_example.py"]
epic: "operations"
---

# US-019: Operate a bounded, observable service

## Story
As an **operator/deployer**, I want **shared Redis lifecycle, TTLs on call state, bounded history and a health endpoint, plus CI, lint and current docs**, so that **I can run and diagnose the service in production without leaks**.

## Acceptance Criteria
- [x] AC-1: Given the app starts and stops, when lifespan events run, then a single Redis pool is created and closed.
- [x] AC-2: Given a call ends, when its state key ages, then a TTL expires it; caller_turns and history are bounded and WatchError retries are capped.
- [x] AC-3: Given a monitor probes the service, when GET a health endpoint, then status is returned and structured logs omit PII.
- [x] AC-4: Given a change is pushed, when CI runs, then lint and the full pytest suite incl. adversarial tests run on Python 3.11+ with Redis >= 6.2.

## Test Coverage
| Criterion | Test file | Description |
|-----------|-----------|-------------|
| AC-1 | tests/test_resource_bounds.py::test_lifespan_creates_one_shared_client_and_closes_once; test_relay_and_webhooks_do_not_close_shared_client; tests/test_state_machine.py::test_client_ownership (PLAN-005) | Given the app starts and stops, when lifespan events run, then a single Redis pool is created and closed. |
| AC-2 | tests/test_state_machine.py::test_state_ttl_set_and_refreshed_on_every_write, test_watch_retries_bounded_then_state_contention; tests/test_resource_bounds.py::test_relay_caps_turns_history_and_prompt (PLAN-005) | Given a call ends, when its state key ages, then a TTL expires it; caller_turns and history are bounded and WatchError retries are capped. |
| AC-3 | tests/test_observability.py (PLAN-006) | Given a monitor probes the service, when GET a health endpoint, then status is returned and structured logs omit PII. |
| AC-4 | .github/workflows/ci.yml (PLAN-007); tests/test_env_example.py | Given a change is pushed, when CI runs, then lint and the full pytest suite incl. adversarial tests run on Python 3.11+ with Redis >= 6.2. |
