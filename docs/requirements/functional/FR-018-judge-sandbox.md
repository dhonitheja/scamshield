---
id: "FR-018"
title: "Judge sandbox"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-19"
author: "claude"
source_files: ["backend/app/sandbox.py", "backend/app/rate_limit.py"]
test_files: ["tests/test_sandbox.py"]
depends_on: ["FR-016", "FR-017"]
spec_refs: ["IDEA.md §10", "docs/design/adrs/ADR-025-judge-sandbox.md"]
---

# FR-018: Judge sandbox

### FR-018.1: Off by default
`/demo`, `/sandbox/*` and `/ws/sandbox` SHALL return 404 / close 1008 unless `SANDBOX_ENABLED=1`.

### FR-018.2: Who can be called
A call SHALL be placed only to an E.164 number listed in `SANDBOX_ALLOWLIST`, after a valid single-use proof of work, at most once per number per hour, and within `SANDBOX_HOURLY_CAP` calls per hour overall. Refusals SHALL NOT reveal the allowlist.

### FR-018.3: The call
The call SHALL have `time_limit=180` and enable keypad digits. The scammer SHALL be scripted (no model), open and close with a demo disclosure, never ask for real data, play labelled Guardian warnings chosen by `whisper.decide`, and end on a 9. The judge SHALL get one summary SMS. Judge speech SHALL NOT be stored or logged.

**Acceptance Criteria:** `tests/test_sandbox.py` (13 tests): off by default; page lists scenarios and dial-in but not the allowlist; one call per hour; unlisted, malformed and unknown-scenario requests refused; proof of work checked and single use; hourly cap; TwiML capped at 180 s with `dtmfDetection`; whisper then 9 ends the call with summary and no speech in logs; silent judge hears the whole script; unsigned or bad setup refused; voice TwiML enables keypad digits.
