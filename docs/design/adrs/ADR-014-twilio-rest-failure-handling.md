---
id: "ADR-014"
title: "Twilio REST failure handling and alert claim release"
type: "adr"
status: "accepted"
version: "1.1"
created: "2026-12-11"
author: "adr-author-agent"
supersedes: []
superseded_by: ""
satisfies_nfr: ["NFR-003"]
evidence: "implemented"
---

# ADR-014: Twilio REST failure handling and alert claim release

## Status
Accepted
(new decision; accepted by the user at the Design sign-off, 2026-12-11)

## Implementation
Implemented in PLAN-004: `twilio_call` wrapper and `TwilioCallError` in `twilio_webhooks.py` (SDK `TwilioHttpClient` timeout 4 s, a constant; class-only logs); hangup and `end_call` use 2 attempts, transfer 1; dashboard `call_errors` maps `TwilioCallError` to 502 (including hangup, state closed); `/twilio/sms` returns 403 for an unconfigured channel and empty TwiML on Twilio failure or missing `SENIOR_PHONE_NUMBER`; `CallStateMachine.release_alert` is called from `notify_risk`. Accepted defaults: a failed transfer keeps the token consumed, but PLAN-010 reverts the state with `CallStateMachine.cancel_transfer` (APPROVED_TRANSFER back to the risk-derived SCREENING/REVIEW) so screening resumes and the caregiver can issue a new approval and retry (single attempt unchanged; dashboard 502 and empty SMS TwiML unchanged); a missing `SENIOR_PHONE_NUMBER` on the dashboard transfer stays 500 (still open after PLAN-005). Known gaps: an Urgent SMS whose send failed is lost if the caller goes silent before another assessed turn; a read timeout after Twilio already applied the `<Dial>` is reported as a failure, so a quick caregiver retry can dial the senior twice (W-2, the cost of reverting; retry stays a manual caregiver decision).

## Context
Known failure paths (NFR-003): `transfer_call` consumes the token and sets APPROVED_TRANSFER before `update_call`; `hangup_call` closes state before `update_call`; a Twilio error becomes a 500 with no compensation. `/twilio/sms` catches only `KeyError`/`ValueError`, so `TwilioRestException` or `RuntimeError` from `phone()` yields 500 after the HANGUP code was GETDEL'd. `deliver_alert` swallows errors after the claim was consumed, losing the alert. A new REST client is built per call with no timeout, and `asyncio.wait_for` cannot stop a thread.

## Decision
We will add one wrapper around `update_call`/`send_sms` that builds the SDK client with its own timeout (the REST client must carry the timeout, since the thread cannot be cancelled). Then:
- Terminal end/hangup: bounded retry (2 attempts); state is always closed (fail-closed).
- Transfer: one attempt; failure maps to 502 on the API and empty TwiML on SMS; the credential is already consumed and this is documented.
- Alerts: add `release_alert` so a pre-delivery send error releases the claim and a later turn can retry. We prefer a duplicate SMS to a lost Urgent SMS.

## Alternatives considered
- Retry transfer: risks a duplicate transfer to the senior; rejected.
- Un-consume the credential on failure: reopens a replay window; rejected.
- Keep claim-before-send as is: simplest but loses alerts; rejected.

## Consequences
- Behavior change: ARCHITECTURE.md currently says delivery failure can use the band's "one attempt". Under this ADR a failed pre-delivery send releases the claim, so the band may send more than once. FR-008 wording "one SMS per band" becomes "at most one successful SMS per band, possibly more attempts".
- Positive: no lost Urgent alerts; no 500 after a consumed code; bounded blocking threads.
- Negative: possible duplicate SMS; a failed transfer still burns the credential; adds NO `CallSnapshot` fields (`release_alert` reuses `review_alert_claimed`/`urgent_alert_claimed`) but changes `state_machine.py`, so ship it in the same change set as ADR-012(A) and ADR-016. FR-015 AC-1 "update_call exactly once" holds on the success path; a failed terminal end gets one more attempt.
