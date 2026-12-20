---
id: "FR-019"
title: "Guardian Whisper conference bridge (flagged)"
type: "functional"
priority: "P1"
status: "accepted"
implementation_status: "implemented (not proven live)"
version: "1.0"
created: "2026-12-19"
author: "claude"
source_files: ["backend/app/whisper_bridge.py", "backend/app/twilio_webhooks.py"]
test_files: ["tests/test_whisper_bridge.py"]
depends_on: ["FR-017"]
spec_refs: ["IDEA.md §6", "docs/design/adrs/ADR-020-coach-leg-spike.md", "docs/design/adrs/ADR-027-whisper-bridge.md"]
---

# FR-019: Guardian Whisper conference bridge

### FR-019.1: Flag
With `WHISPER_BRIDGE` unset, an approved transfer SHALL use `<Dial>` as before, and `/twilio/conference`, `/twilio/senior-leg`, `/twilio/whisper` SHALL return 404 and `/ws/whisper` SHALL close 1008.

### FR-019.2: Conference transfer
With the flag on, an approved transfer SHALL place the caller in a conference named by a random UUID, record room → caller in Redis with the call-state TTL, and not dial the senior until the caller's join callback. A failed transfer SHALL remove the room key.

### FR-019.3: Legs
The caller's join SHALL dial the senior once; the senior's join SHALL add a coaching leg once that targets only the senior. Callbacks for unknown rooms, or a caller join whose CallSid does not match, SHALL do nothing.

### FR-019.4: Failure
A coach failure SHALL leave the call running. A senior dial failure or unanswered senior leg SHALL return the caller to screening once.

### FR-019.5: Whisper
The coach socket SHALL speak only `whisper.TEMPLATES` lines chosen by `whisper.decide` from `verify()`-grounded categories, never caller text, and SHALL NOT change risk or state. A keypad 9 SHALL run `senior_digit`.

**Acceptance Criteria:** `tests/test_whisper_bridge.py` covers each clause, plus unsigned callbacks (403) and bad WebSocket signatures (close).
