---
id: "PLAN-007"
title: "NFR-007 tooling: pyproject, Ruff, mypy, CI, .env.example, dev requirements"
type: "implementation-plan"
status: "approved"
tier: "complex"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement NFR-007 item 5 (and NFR-008 item 5) per accepted ADR-018: pyproject.toml, Ruff lint+format, non-strict mypy on backend/app, GitHub Actions CI on Python 3.11 and 3.13 with coverage and dashboard build, .env.example, requirements-dev.txt; covers US-019 AC-4. No runtime behavior change."
addresses_fr: []
addresses_nfr: ["NFR-007", "NFR-008"]
addresses_us: ["US-019"]
constrained_by_adrs: ["ADR-018", "ADR-016", "ADR-011"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-007: NFR-007 tooling (pyproject, Ruff, mypy, CI, .env.example)

## Summary
This plan adds the maintainability tooling that ADR-018 decided on: `pyproject.toml` with pytest, Ruff and mypy config, `requirements-dev.txt`, a GitHub Actions workflow (ruff check, ruff format --check, mypy, pytest with coverage on Python 3.11 and 3.13, plus `npm ci && npm run build` for the dashboard), and `.env.example`. It does not change runtime behavior. It closes US-019 AC-4, NFR-007 item 5 and NFR-008 item 5.

**ADR-018 vs. the orchestrator's minimal scope.** ADR-018 is accepted and takes precedence. It requires three things the change request marked as optional: Ruff **format** (not lint only), a **3.11 + 3.13** matrix, and **coverage**, plus the **dashboard build**. All four are in scope. Pre-commit, extra tools, and anything else ADR-018 does not name stay out.

**Security-Impact: YES (low).** The plan adds a CI workflow (supply chain and token scope), a `.env.example` (risk of committing a real `.env`), and dev-only dependencies. It adds no runtime dependency and changes no call-control path.

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| NFR-007 | Maintainability: tests, current docs, lint and CI | Item 5: linter, type checker, CI workflow, `pyproject.toml`, `.env.example`. Coverage threshold is decided here (see Open Decisions). Items 1-3 must stay true: 166 tests pass, adversarial suite unchanged, ranges stay in `requirements.txt`. Item 6 (new adversarial tests) is out of scope. |
| NFR-008 | Portability: runtime and dependency matrix | Item 5: the CI matrix checks item 1 (Python 3.11+: 3.11 and 3.13), item 2 (Redis >= 6.2 through fakeredis, see Risk), item 3 (requirements ranges, installed fresh in CI) and item 4 (dashboard builds on the pinned Next 16.5.1 / React 19.3.1 via `npm ci`). |
| US-019  | Operate a bounded, observable service | AC-4: when a change is pushed, CI runs lint and the full pytest suite, including adversarial tests, on Python 3.11+ with Redis >= 6.2. |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-018 | pyproject (metadata, requires-python >=3.11, pytest testpaths + pythonpath ["."]); Ruff lint+format; mypy non-strict on backend/app; non-app tooling excluded; GH Actions 3.11 + 3.13 with ruff, mypy, pytest + coverage (gate TBD, 80 suggested) and `npm ci && npm run build`; `.env.example` with every var; `requirements-dev.txt` split | Every bullet is implemented as written. The coverage gate is set from the first measurement (Open Decision 1). mypy has no `strict`. `build_spec.py`, `parallel_team.py` and `team_mcp.py` go in Ruff `extend-exclude` and are outside mypy `files`. |
| ADR-016 | Shared Redis client; tests use fakeredis | CI starts no Redis service. The suite stays fakeredis-only, as CLAUDE.md requires. |
| ADR-011 | Regex redaction at boundaries | Lint fixes must not touch the `security.redact` patterns, apart from formatter whitespace. If Ruff flags a regex (for example W605 or invalid escape), fix it with a raw string only and re-run `tests/test_adversarial.py`. |

## ADR Conflicts (if any)
- None. The orchestrator's "format only if ADR says so; no matrix" defaults are overridden by ADR-018, which requires format and the 3.11/3.13 matrix. This is not an ADR conflict.

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| Real secrets committed through a copied `.env` | Add `.env` to `.gitignore` (it is missing today). `.env.example` holds only obvious placeholders (`changeme`, `+15550000001` style E.164 test numbers, `ACxxxxxxxx...`). It contains no real SIDs, tokens or keys. Header comment: "the app does not load this file; export the variables or use your process manager". | `.gitignore`, `.env.example` |
| CI token scope and supply chain | `permissions: contents: read` at workflow level. No `secrets.*` are referenced, because tests use fakeredis and mocks and make no network calls. Use only first-party actions (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`). Trigger on `push` and `pull_request` only, never `pull_request_target`. | `.github/workflows/ci.yml` |
| New dev dependencies (ruff, mypy, pytest-cov) | Dev-only. Pin them exactly in `requirements-dev.txt` and keep them out of `requirements.txt` (runtime). No DI doc is needed because nothing is added to the runtime surface. | `requirements-dev.txt` |
| Lint autofix silently changing security code | Run `ruff check --fix` with the default **safe** fixes only, never `--unsafe-fixes`. Review the diff to `security.py`, `state_machine.py`, `twilio_webhooks.py` and `ws_relay.py` by hand. The full suite must still pass with 166 tests. | backend/app/* |

## Source File Changes

### pyproject.toml (new)
- **CS reference:** CS-008 change 4
- **What to change:** Create the file with this content. Runtime deps stay in `requirements.txt`, so there is no `dependencies` and no `[build-system]`, because the project is not packaged.
```toml
[project]
name = "scamshield"
version = "0.2.0"
description = "Twilio ConversationRelay voice agent that screens inbound calls for a senior"
requires-python = ">=3.11"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]

[tool.coverage.run]
source = ["backend/app"]

[tool.coverage.report]
fail_under = 80   # Open Decision 1: min(80, floor(first measurement))

[tool.ruff]
target-version = "py311"
line-length = 120          # existing code is written to 120 (backend/app max line = 120)
extend-exclude = ["build_spec.py", "parallel_team.py", "team_mcp.py", "dashboard"]

[tool.ruff.lint]
select = ["E4", "E7", "E9", "F", "B"]   # Ruff defaults + bugbear; no I/UP/E501 (churn, no bug value)

[tool.mypy]
python_version = "3.11"
files = ["backend/app"]
warn_unused_ignores = true
# non-strict per ADR-018; see Open Decision 2 for check_untyped_defs

[[tool.mypy.overrides]]
module = ["twilio.*"]
ignore_missing_imports = true   # twilio 9.x ships no py.typed (verified in .venv)
```
- **Functions/classes affected:** none
- **Side effects:** `pythonpath = ["."]` lets bare `pytest` import `backend.app`, which today only works through `python -m pytest`. The sibling-module test imports (`from test_adversarial import ...`) keep working because `tests/` has no `__init__.py` and pytest's default rootdir prepend import mode still applies. Do not add `tests/__init__.py`.

### requirements.txt
- **What to change:** Remove `pytest>=8,<10` and `fakeredis>=2.23,<3`, which move to dev. Keep every runtime range unchanged (NFR-007 item 3, NFR-008 item 3).
- **Side effects:** `pip install -r requirements.txt` no longer installs test tools, so the docs must point developers to `requirements-dev.txt`. The `test_state_machine` subprocess test imports only `backend.app.state_machine`, so it is unaffected.

### requirements-dev.txt (new)
```text
-r requirements.txt
pytest>=8,<10
fakeredis>=2.23,<3
pytest-cov>=5,<8
ruff==<exact version resolved at implementation>
mypy==<exact version resolved at implementation>
```
- **Rule:** Pin ruff and mypy **exactly** (`==`), because their rules and format output change between minors and an unpinned version would make CI flaky. The Code Author installs the latest versions, records the resolved ones and writes them in. Pytest and fakeredis keep their existing ranges. `requests` (imported by `tests/test_twilio_failures.py`) comes in transitively with `twilio`, so it is not listed.

### .github/workflows/ci.yml (new)
```yaml
name: ci
on: [push, pull_request]
permissions:
  contents: read
jobs:
  python:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.13"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
          cache: pip
          cache-dependency-path: requirements*.txt
      - run: python -m pip install -r requirements-dev.txt
      - run: ruff check .
      - run: ruff format --check .
      - run: mypy
      - run: python -m pytest -q --cov --cov-report=term-missing
  dashboard:
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: dashboard
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: dashboard/package-lock.json
      - run: npm ci
      - run: npm run build
```
- **Notes:** Leave `fail-fast` at its default. No Redis service and no env vars, because tests set what they need through monkeypatch. Node 22 satisfies Next 16's Node >= 20.9 requirement. `mypy` reads `files` from pyproject. `--cov` reads `source` and `fail_under` from pyproject.

### .env.example (new)
- **What to change:** Add every variable from CLAUDE.md, grouped, with safe placeholders and a one-line comment each. Optional variables are commented out and show their defaults.
```dotenv
# ScamShield environment. The app does NOT load this file; export these vars
# (or use your process manager). Never commit a filled-in copy (.env is gitignored).

# Public HTTPS origin, no path (used for TwiML URLs and Twilio signature checks)
PUBLIC_BASE_URL=https://example.ngrok.app

# Twilio
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=changeme
TWILIO_PHONE_NUMBER=+15550000001        # E.164; the screening number
CAREGIVER_PHONE_NUMBER=+15550000002     # only accepted inbound SMS sender; unset = alerts skipped
SENIOR_PHONE_NUMBER=+15550000003        # transfer <Dial> target

# Anthropic
ANTHROPIC_API_KEY=changeme
ANTHROPIC_MODEL=changeme-model-id
# ANTHROPIC_CLASSIFIER_MODEL=           # optional; falls back to ANTHROPIC_MODEL

# Redis
REDIS_URL=redis://localhost:6379/0

# Dashboard / controls
DASHBOARD_TOKEN=changeme                # bearer for /api/*; unset = 401 (fail-closed)
# ROSE_DURATION_SECONDS=120             # Grandma Rose duration; hard max 600 enforced in code
# DISCONNECT_DELAY_SECONDS=45           # valid 5-300; invalid value fails at import
# CALL_STATE_TTL_SECONDS=86400          # must be > 600; invalid value fails at import

# Dashboard (Next.js) side
# BACKEND_ORIGIN=http://127.0.0.1:8000  # next.config.mjs rewrites /api/* here
```

### .gitignore
- **What to change:** Append `.env` (and `.coverage`, which pytest-cov writes to the repo root). Two lines.

### backend/app/*.py and tests/*.py (lint and format fixes)
- **CS reference:** none (style only)
- **Order (each step is its own reviewable diff, and pytest must stay at 166 passed after each):**
  1. `ruff format .`: a one-time reformat at line length 120. ADR-018 accepts this churn ("first-run lint/format churn"). It is whitespace, quotes and wrapping only, with no semantic change. No test reads source text: the only `Path` use is `test_state_machine` subprocess cwd.
  2. `ruff check --fix .` (safe fixes only), then fix the rest by hand. Expected findings are few. A rough AST scan found possibly unused imports in `tests/test_resource_bounds.py` (`hashlib`) and `tests/test_twilio_failures.py` (`re`). Bugbear may flag B008 (`Depends(...)` in defaults, the FastAPI idiom). If it does, add `extend-immutable-calls = ["fastapi.Depends", "fastapi.Header"]` under `[tool.ruff.lint.flake8-bugbear]` rather than editing routes. It may also flag B904 (`raise ... from`) in `except` blocks. Do **not** add `from err` where the code deliberately avoids chaining: `twilio_call` raises `TwilioCallError` "without chaining" (ADR-014), and logs must not carry exception text (ADR-017). Use `from None`, which keeps the no-chain behavior, or a line `# noqa: B904` with a reason.
  3. The `dashboard_api.py` re-export line `from .events import STREAM, publish_call` is used locally, so F401 should not fire. If it does, add `# noqa: F401` there. Keep the existing comment.
- **Rule:** Do not refactor and do not rename. Any fix that would change control flow should get a `# noqa: <code>` with a reason instead, and the Code Author lists it in the hand-off.
- **Side effects:** none at runtime.

### backend/app/*.py (type fixes)
- **What to change:** Run `mypy` (non-strict, Python 3.11 target). Fix real findings with annotations only, for example `Optional` defaults or narrowing `None`. Redis asyncio stub issues (`Awaitable[Any] | Any` returns) get a line-level `# type: ignore[<code>]` with a short reason. No module-wide `ignore_errors` unless a module has more than about 10 stub-only errors, and the hand-off must state that and its reason. The only planned override is the `twilio.*` missing-imports override above.
- **Expected:** most functions in `backend/app` are unannotated, and non-strict mypy skips their bodies, so default mode should pass with zero to a few fixes.

## New Test Scenarios
### (none: CI is the verification)
- **Reasoning:** US-019 AC-4 is satisfied by the workflow running lint and the full suite. A pytest that parses `ci.yml` would test YAML, not behavior (ponytail: skipped).
- **Test Author task:** none. **Regression gate:** the existing 166 tests pass unchanged on the local interpreter (3.13) after every step above. The Test Author should only update the US-019 AC-4 row in the coverage table, pointing it to `.github/workflows/ci.yml`.

## Build & Test Verification
Run locally from the repo root on Windows, in this order:
```sh
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
.venv\Scripts\python -m mypy
.venv\Scripts\python -m pytest -q --cov --cov-report=term-missing   # expect 166 passed, coverage >= fail_under
.venv\Scripts\python -m pytest -q                                   # bare run still works (no cov flags needed)
cd dashboard; npm ci; npm run build
```
- Expected: ruff and mypy are clean, 166 passed, and the coverage gate is met. Record the measured coverage percentage in the hand-off.
- Python 3.11 cannot be checked locally (the venv is 3.13.14). The first CI run is the 3.11 check. The code already requires 3.11 (`asyncio.timeout`, `StrEnum`), and `target-version`/`python_version` = 3.11 make Ruff and mypy flag newer syntax.

## Risk Assessment
- **High change impact:** the one-time `ruff format` touches nearly every Python file (tests have 284 lines over 88 characters and 5 over 120). This is diff noise, not behavior. Mitigation: commit it separately, with a message like `style: ruff format (ADR-018)`, so blame and review stay readable. If you want to minimize the diff, run the format first and lint after.
- **Backward compatibility:** `pip install -r requirements.txt` no longer installs pytest or fakeredis. Developers must use `requirements-dev.txt`. Docs are updated below.
- **Redis >= 6.2 (US-019 AC-4):** CI covers this through fakeredis, whose default emulated server version is 7.x and which implements GETDEL and Streams. Running against a real Redis service is not done (see Open Decision 3).
- **Python 3.13 in CI vs. the 3.11 floor:** Both are tested. Pins with `<` caps (`redis<8`, `twilio<10`) resolve the same on both.
- **Coverage tool:** this adds `pytest-cov` (dev only). If coverage turns out below 80, the gate is set to the measured floor and is not raised by writing tests in this plan.
- **Platform:** CI runs on ubuntu-latest and development happens on Windows. Path-sensitive tests were not seen (the subprocess test uses `sys.executable` and `Path`).

## New Requirements (if any)
- None. This plan implements the existing NFR-007 item 5 and NFR-008 item 5.

## Docs to Update (for Code Author / Requirements Sync)
- `CLAUDE.md`: Commands become `pip install -r requirements-dev.txt` plus `ruff check .`, `ruff format .` and `mypy`. Replace "No linter/formatter is configured" with "Ruff (lint + format, line length 120) and non-strict mypy on backend/app; CI in `.github/workflows/ci.yml`", and mention `.env.example`. CLAUDE.md is project configuration, so the orchestrator should confirm this edit with the user.
- `docs/ARCHITECTURE.md` setup block: change the `pip install` line to `requirements-dev.txt` and point to `.env.example`.
- Requirements Sync: NFR-007 item 5 becomes implemented (record the coverage gate value). NFR-008 item 5 becomes implemented (3.11 + 3.13, fakeredis for Redis). Check US-019 AC-4. Update both traceability matrices. CS-008 change 4 becomes implemented (PLAN-007). The `design-traceability.md` note "ADR-018 is still planned" becomes implemented. Add `sdlc-metadata.yml` plans: `PLAN-007`.

## Open Decisions (recommended defaults; proceed with defaults unless the user overrides)
1. **Coverage gate:** `fail_under = min(80, floor(measured))` from the first local run. Default: 80 if the measurement is at least 80. Record the number in NFR-007.
2. **mypy `check_untyped_defs`:** The default is off, per ADR-018 "non-strict". The Code Author may try it once. Keep it only if every resulting fix is annotation-only and there are no more than about 10. Otherwise leave it off and note it as a follow-up.
3. **Real Redis service in CI:** The default is no. Tests are fakeredis-only by project convention, and fakeredis emulates Redis 7.x, which is at least 6.2. Add a `redis:6.2` service only if a future integration test needs one.
4. **Ruff rule set:** The default is `E4,E7,E9,F,B`. Adding `I` (isort) and `UP` was rejected because of extra churn and because the sibling `test_*` imports would be misclassified. Revisit with mypy strict later.
5. **Non-app tooling:** These files still exist on disk but are gitignored, so CI never sees them. Exclude them in Ruff anyway so a local `ruff check .` is clean. They are outside mypy `files`.

## As-built (Requirements Sync, 2026-12-12)
- Shipped as planned: `pyproject.toml`, `requirements-dev.txt` (ruff==0.17.7, mypy==2.4.1), `.github/workflows/ci.yml`, `.env.example`, `.gitignore` (`.env`, `.coverage`), one-time Ruff format (22 files).
- Deviations: Ruff `extend-exclude` also has `*.md` (Ruff 0.17 formats Markdown code fences); `flake8-bugbear extend-immutable-calls` for `fastapi.Depends`/`Header`; mypy uses `check_untyped_defs` (Open Decision 2) with 5 narrow `type: ignore` (logging_setup marker attribute; ws_relay messages arg-type, aclosing type-var, playback index; main readyz union-attr/arg-type).
- Coverage gate 80, measured 96.27%. Suite 168 passing (was 166).
- Added outside the plan's test list: `tests/test_env_example.py` (2 tests: every env var read in `backend/app` is in `.env.example`; no real-looking secrets or phone numbers).
- Python 3.11 is verified only by the first CI run.
