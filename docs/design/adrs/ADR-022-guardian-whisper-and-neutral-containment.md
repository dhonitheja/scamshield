# ADR-022: Guardian Whisper policy and neutral containment agent

Status: Accepted in part (2026-12-19). Amends ADR-008. Delivery of whispers (coach leg or fallback) is not decided; it waits on ADR-020's live proof.

## Decision
1. **Whisper policy is pure code** (`backend/app/whisper.py`). The model only classifies categories (already quote-verified). Code maps a verified category to one fixed template under 12 words, picks by priority (code/PIN, payment, remote access, secrecy, urgency), applies a 30 s per-category cooldown, and queues instead of playing while the senior speaks, except code and payment triggers. No caller text enters a whisper. The model has no call-control authority.
2. **Grandma Rose is retired.** `CONTAINMENT_PROMPT` is a neutral automated assistant: no persona, no stories, no baiting, no questions, one short sentence. `ROSE_PROMPT` stays as an alias so existing wiring and tests keep working.
3. **Containment ends within 60 s.** `CONTAINMENT_MAX_SECONDS = 60` replaces the 120 s default and 600 s hard max (ADR-008). The deadline is still enforced in code against persisted state.
4. **Press 9** (`twilio_webhooks.senior_digit`, `CallStateMachine.escalate`): exactly `"9"` while the call is APPROVED_TRANSFER sets peak 70 and CONTAINMENT (permanent, approval token deleted), replaces the caller's TwiML with `<Connect><ConversationRelay>` (ends the `<Dial>`, so the senior leaves; the relay's CONTAIN line and 45 s auto-disconnect take over), and texts the family `Urgent ... Reply HANGUP <code>`. Any other digits, a 9 before the bridge, or a repeated 9 do nothing. A failed re-bridge keeps CONTAINMENT and still alerts. To keep this reachable, a relay leaving an APPROVED_TRANSFER call now only detaches (`relay_id = None`) instead of closing it; `/twilio/status` (external close) or the state TTL ends the call record. Dashboard consequence: a transferred call shows APPROVED_TRANSFER until Twilio reports it over.
5. Dashboard wording says "containment agent". Internal names (`rose_*`, `ROSE_DURATION_SECONDS`) are kept to avoid a risky rename; revisit at release.

## Not yet built
Conference bridge, whisper delivery, coach-join failure handling, and the route that feeds the senior's digits to `senior_digit`. A `<Dial>` leg gives no mid-call keypad source, so that entry point waits on the delivery decision (ADR-020). No public rate limiter exists in the app yet; tracked for Phase 8.

## STRIDE
- Spoofing: a caller cannot trigger a press 9; DTMF will come only from the senior's leg (to be built and tested).
- Tampering: templates are constants; whisper text is never built from transcript.
- Repudiation: each whisper decision will publish a dashboard event.
- Information disclosure: whispers carry no PII; containment prompt forbids confirming household details.
- Denial of service: cooldown bounds whisper rate; the 60 s cap bounds containment cost.
- Elevation: neither component can transfer, dial, hang up or pick a destination.
