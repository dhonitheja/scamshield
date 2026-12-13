---
id: "ADR-018"
title: "Tooling: pyproject, Ruff, mypy, CI, env example, split test deps"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-007", "NFR-008"]
evidence: "implemented"
---

# ADR-018: Tooling: pyproject, Ruff, mypy, CI, env example, split test deps

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

Implemented in PLAN-007. As built: Ruff rules `E4,E7,E9,F,B` (no isort/UP), line length 120, `build_spec.py`, `parallel_team.py`, `team_mcp.py`, `dashboard` and `*.md` excluded (Ruff 0.17 formats Markdown code fences); coverage gate `fail_under = 80` (measured 96.27%); mypy non-strict with `check_untyped_defs`; no real Redis in CI (fakeredis emulates 7.x); actions pinned to major tags (SHA pins if supply-chain hardening becomes a requirement); no pre-commit. `tests/test_env_example.py` keeps `.env.example` complete.

## Context
NFR-007/NFR-008: there is no `pyproject.toml`, linter, type checker, CI or `.env.example`; tests share `requirements.txt`; the repo contains non-app tooling (`build_spec.py`, `parallel_team.py`, `team_mcp.py`).

## Decision
We will add:
- `pyproject.toml` (project metadata, `requires-python >=3.11`, pytest `testpaths` and `pythonpath ["."]`).
- Ruff for lint and format; mypy non-strict on `backend/app`; non-app tooling excluded from lint.
- GitHub Actions on Python 3.11 and 3.13 running ruff, mypy and pytest with coverage (initial gate TBD after the first measurement, 80 suggested), plus `npm ci && npm run build` for the dashboard.
- `.env.example` listing every env var, including new ones (`DISCONNECT_DELAY_SECONDS`, `CALL_STATE_TTL_SECONDS`).
- `requirements-dev.txt` split from runtime requirements.

## Alternatives considered
- flake8+black+isort: more tools for the same coverage; rejected.
- mypy strict now: noisy on existing code; deferred.
- No CI: leaves regressions undetected; rejected.

## Consequences
- Positive: consistent style and typing signals; portability checked on two Python versions.
- Negative: first-run lint/format churn; CI minutes; mypy non-strict leaves gaps; the coverage gate number is an open choice.
