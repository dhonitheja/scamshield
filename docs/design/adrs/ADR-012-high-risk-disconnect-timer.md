---
id: "ADR-012"
title: "FR-015 high-risk disconnect timer: mechanism and delay"
type: "adr"
status: "accepted"
version: "1.0"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-001", "NFR-003"]
focus_track: "security"
evidence: "partial"
---

# ADR-012: FR-015 high-risk disconnect timer: mechanism and delay

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

## Context
FR-015 requires that a call in CONTAINMENT is disconnected automatically after a delay unless Rose is active. Before PLAN-001, a high-risk caller who kept talking was contained indefinitely (ADR-001, ADR-008). Constraints:
- Rose can be started only from the dashboard (no SMS command) and only in CONTAINMENT, so the disconnect delay is the caregiver's only window to enable it. The delay must also cover TTS of the CONTAIN line.
- A silent caller already gets a reprompt at 15 s (`SILENCE_SECONDS`) and an end at about 30 s. A caller who keeps talking resets silence, so FR-015 is what bounds a talking scammer.
- Existing bug relevant to FR-015 AC-2: in `ws_relay.py` `finally`, `close_message` (~:262) runs before `gather(alerts)` (~:266), so a late `deliver_alert` hits `claim_alert` on a closed call and the Urgent SMS is silently lost.

## Decision
Two explorers disagreed on the mechanism and the value. Neither is chosen here.

The mechanism (A or B) and the delay value are NOT decided here; see Alternatives considered below.

**Decided at Design sign-off (2026-12-11): Option B (relay-local timer) with a default delay of 45 s, configurable via `DISCONNECT_DELAY_SECONDS` (valid 5-300).** Option A and the other delay ranges are recorded below as rejected alternatives.

Decided in principle (both explorers agree; independent of A/B and value):
1. TOCTOU guard: `close_message(sid, unless_rose=True)` is checked inside `_update` and skips closing only when Rose is active AND `now < rose_deadline`. This is required because `rose_active` (`state_machine.py:41-42`) is `rose_deadline is not None` and stays true after the deadline passes. The shared `end_call` helper passes `unless_rose` only for reason "disconnect"; Rose expiry (reason "rose_expired") always closes, even though `rose_active` is still true.
2. Claim/gather alerts before `close_message` (fixes the lost-Urgent bug above).
3. One shared `end_call` helper used by Rose expiry and disconnect, with `update_call` in try/except so a Twilio error cannot skip `ws.close`. FR-015 AC-1 ("update_call exactly once") covers the success path only; on failure ADR-014 allows a second bounded attempt.
4. Re-arm on Rose off (AC-5).
5. Reattach applies the same rule (AC-4).

## Alternatives considered
Mechanism:
- Option A: persisted `disconnect_at` in `CallSnapshot`, set on entering CONTAINMENT without Rose, enforced by the existing 0.25 s control poll like the Rose deadline. Survives reconnect; the dashboard could show a countdown. Cost: a snapshot schema change (new field needs a default; rolling-deploy hazard, ADR-002) and it ships with ADR-014/016 as one state-machine change.
- Option B: relay-local timer (a loop variable included in the wake calculation). No schema change. Reattach re-arms a fresh delay. Cost: no dashboard countdown; a reconnecting caller resets the clock, so total containment time is only bounded per socket.

Delay options (env `DISCONNECT_DELAY_SECONDS`, valid 5-300):
- 10-15 s: fires before the 15 s silence reprompt (architecture explorer's view: keep it below 15 s). Cost: little time for the caregiver to start Rose; may cut off the CONTAIN line mid-speech.
- 30-45 s: decisions explorer recommends 45 s. Cost: the scammer talks for up to 45 s more; it passes the 15 s silence reprompt, so silent callers hit the existing silence path first.
- 60-120 s: generous caregiver window. Cost: longest exposure.


## Consequences
- Positive: a talking scammer is bounded; the Urgent alert is no longer dropped on close; Rose expiry gets the same hardening.
- Negative: legitimate callers falsely scored 70+ are hung up (accepted by FR-015; the sticky peak of ADR-005 makes this one-way); ARCHITECTURE.md containment/silence text, API.md "Timeouts and disconnects", FR-011 and the `page.js` Rose button logic go stale (the latter addressed by PLAN-009 with a static notice) and must be updated; ADR-001 and ADR-008 "contain indefinitely" behavior is superseded once accepted. Option A adds snapshot fields; Option B adds nothing to Redis.
