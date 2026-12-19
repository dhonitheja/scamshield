---
id: "FR-016"
title: "Telephony trust signals (STIR/SHAKEN, Lookup line type)"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented"
version: "1.0"
created: "2026-12-19"
author: "claude"
source_files: ["backend/app/twilio_webhooks.py", "backend/app/ws_relay.py"]
test_files: ["tests/test_telephony_signals.py", "tests/test_kinship_telephony.py"]
depends_on: ["FR-005", "FR-006"]
spec_refs: ["IDEA.md §7", "docs/design/adrs/ADR-021-telephony-trust-signals.md"]
---

# FR-016: Telephony trust signals

## Requirements

### FR-016.1: STIR/SHAKEN
`StirVerstat` from the voice webhook SHALL be forwarded only if it matches `[A-Za-z0-9-]{1,40}`. Any `TN-Validation-Failed*` value (including `-Diverted`, `-Passthrough`) and `No-TN-Validation` SHALL add +15. Passed values, `NULL`, a missing or unknown value SHALL add 0.

### FR-016.2: Lookup line type
When `LOOKUP_ENABLED=1`, a `nonFixedVoip` line type SHALL add +10. Lookup SHALL run off the reply path, time out after 3 s, and cache successes per number for 1 h under a hashed key. Failures and timeouts SHALL add 0 and SHALL NOT be cached.

### FR-016.3: Never decisive
These signals SHALL only add bounded fixed weights. They SHALL NOT end, block or auto-approve a call; no attestation value confers transfer authority.

**Acceptance Criteria:**
- Every `StirVerstat` value above maps to its weight (`test_stir_weights`).
- Cache hit calls Lookup once; timeout is not cached; Lookup error leaves risk 0 (`test_telephony_signals.py`).
- `test_relay_applies_stir_from_setup`: the call is never updated or ended.
