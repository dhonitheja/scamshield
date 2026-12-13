---
id: "NFR-007"
title: "Maintainability: tests, current docs, lint and CI"
type: "nonfunctional"
category: "quality"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "partial"
version: "1.2"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app", "docs/ARCHITECTURE.md", "docs/API.md", "requirements.txt", "requirements-dev.txt", "pyproject.toml", ".github/workflows/ci.yml", ".env.example"]
test_files: ["tests/test_adversarial.py", "tests/test_classifier.py", "tests/test_dashboard_api.py", "tests/test_disconnect.py", "tests/test_env_example.py", "tests/test_observability.py", "tests/test_resource_bounds.py", "tests/test_rose_mode.py", "tests/test_state_machine.py", "tests/test_status_callback.py", "tests/test_twilio_failures.py", "tests/test_twilio_webhooks.py", "tests/test_ws_relay.py"]
verification_method: "test"
---

# NFR-007: Maintainability (ISO/IEC 25010)

## Requirements (implemented)
1. The test suite SHALL pass in full: 168 passing tests across 13 files in `tests/` (count supplied by the coordinator).
2. The adversarial suite (`tests/test_adversarial.py`) SHALL cover: untrusted speech and mocked model output, caller-ID spoofing, late/fabricated evidence, SMS bursts and reserved commands (STOP/END/CANCEL, lowercase and bare HANGUP), Rose toggle at the last second and ROSE_DURATION_SECONDS above 600, and redaction through relay history, Redis keys and replay. Dashboard transfer happy path is covered.
3. Dependency ranges SHALL be declared in `requirements.txt`.
4. `docs/API.md` (104 lines) and `docs/ARCHITECTURE.md` (82 lines) no longer contain Milestone-1 wording (checked by grep); line-by-line accuracy against the code SHOULD be confirmed in Design phase.

5. The repo SHALL have a linter, type checker and CI workflow, plus `pyproject.toml` and `.env.example`. Implemented (PLAN-007, ADR-018): `pyproject.toml` (pytest `testpaths`/`pythonpath`, coverage `source = backend/app` with `fail_under = 80`, measured 96.27%), Ruff lint (`E4,E7,E9,F,B`) and format at line length 120, non-strict mypy on `backend/app` (`check_untyped_defs`, `warn_unused_ignores`, 5 narrow `type: ignore`), `requirements-dev.txt` (ruff and mypy pinned exactly), `.env.example` (guarded by `tests/test_env_example.py`: every env var read in `backend/app` is listed; no real-looking secrets) and `.github/workflows/ci.yml` (`contents: read`, no secrets). Known gaps: no real-Redis CI service (fakeredis only), actions pinned to major tags not SHAs, no pre-commit, no isort/UP rules, dashboard has no lint or tests, Python 3.11 verified only by the first CI run.

## Requirements (planned)
6. Adversarial tests SHALL be added for: the real LLM path with prompt injection (`stream_reply` is always mocked); HANGUP with expired and other-call codes; Rose cutoff while the call is idle; Urgent SMS redaction.
