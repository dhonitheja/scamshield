---
id: "NFR-007"
title: "Maintainability: tests, current docs, lint and CI"
type: "nonfunctional"
category: "quality"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "partial"
version: "1.4"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app", "docs/ARCHITECTURE.md", "docs/API.md", "requirements.txt", "requirements-dev.txt", "pyproject.toml", ".github/workflows/ci.yml", ".env.example"]
test_files: ["dashboard/tests/caregiver-actions.test.jsx", "dashboard/tests/next-config.test.js", "tests/test_adversarial.py", "tests/test_classifier.py", "tests/test_dashboard_api.py", "tests/test_disconnect.py", "tests/test_env_example.py", "tests/test_observability.py", "tests/test_resource_bounds.py", "tests/test_rose_mode.py", "tests/test_state_machine.py", "tests/test_status_callback.py", "tests/test_twilio_failures.py", "tests/test_twilio_webhooks.py", "tests/test_ws_relay.py"]
verification_method: "test"
---

# NFR-007: Maintainability (ISO/IEC 25010)

## Requirements (implemented)
1. The test suite SHALL pass in full: 201 passing tests across 13 files in `tests/` (coverage 97.88% on `backend/app`, `.venv\Scripts\python -m pytest -q --cov`), plus 8 dashboard tests in 2 files (`cd dashboard; npm test`: vitest, jsdom, @testing-library/react; run in CI).
2. The adversarial suite (`tests/test_adversarial.py`) SHALL cover: untrusted speech and mocked model output, caller-ID spoofing, late/fabricated evidence, SMS bursts and reserved commands (STOP/END/CANCEL, lowercase and bare HANGUP), Rose toggle at the last second and ROSE_DURATION_SECONDS above 600, and redaction through relay history, Redis keys and replay. Dashboard transfer happy path is covered. Item 6 additions (PLAN-008): prompt injection through the real classifier and screener path with only `AsyncAnthropic` stubbed, expired and other-call HANGUP codes, and Review/Urgent SMS redaction (9 formats).
3. Dependency ranges SHALL be declared in `requirements.txt`.
4. `docs/API.md` (104 lines) and `docs/ARCHITECTURE.md` (82 lines) no longer contain Milestone-1 wording (checked by grep); line-by-line accuracy against the code SHOULD be confirmed in Design phase.

5. The repo SHALL have a linter, type checker and CI workflow, plus `pyproject.toml` and `.env.example`. Implemented (PLAN-007, ADR-018): `pyproject.toml` (pytest `testpaths`/`pythonpath`, coverage `source = backend/app` with `fail_under = 80`, measured 97.23%), Ruff lint (`E4,E7,E9,F,B`) and format at line length 120, non-strict mypy on `backend/app` (`check_untyped_defs`, `warn_unused_ignores`, 5 narrow `type: ignore`), `requirements-dev.txt` (ruff and mypy pinned exactly), `.env.example` (guarded by `tests/test_env_example.py`: every env var read in `backend/app` is listed; no real-looking secrets) and `.github/workflows/ci.yml` (`contents: read`, no secrets). Known gaps: no real-Redis CI service (fakeredis only), actions pinned to major tags not SHAs, no pre-commit, no isort/UP rules, dashboard has tests (`dashboard/tests`, 8) but no lint, backend suite against a real Redis is not in CI (the TestClient cancels the relay task on context exit). `compose.yaml` (Redis 7.4, loopback, no persistence) and `constraints.txt` (pins, `pip install -r requirements-dev.txt -c constraints.txt`) support local and reproducible runs (PLAN-010).

6. Adversarial tests SHALL cover the real LLM path with prompt injection, HANGUP with expired and other-call codes, Rose cutoff while the call is idle, and Urgent SMS redaction. Implemented (PLAN-008): `test_injected_model_output_through_real_sdk_path` (6 cases; only the Anthropic SDK is stubbed), `test_hangup_code_expired_is_inert`, `test_hangup_code_bound_to_other_call_ends_only_that_call`, `test_alert_sms_bodies_never_carry_caller_pii` (9 formats, Review and Urgent). Rose idle cutoff was already covered by `tests/test_disconnect.py::test_rose_started_before_delay_lets_rose_end_call` and `tests/test_adversarial.py::test_rose_toggle_at_last_second_cannot_extend_live_call` (no new test). The SMS test exposed a redaction leak, fixed in `clean_prompt` and `notify_risk` (NFR-002.8). Known gap: a HANGUP code for an already-closed call still sends the Twilio hangup to its own bound call (ADR-014 recovery path, unpinned by a test).
