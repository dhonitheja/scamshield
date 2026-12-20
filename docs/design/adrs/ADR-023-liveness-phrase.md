# ADR-023: Liveness phrase and dashboard safe-word setup

Status: Accepted (2026-12-19). Requirement: FR-017.

## Context
A cloned voice can be pre-recorded or driven by a slow text-to-speech pipeline. Asking for a fresh, unpredictable phrase mid-call adds cost and delay for that attacker at almost no cost to a real relative.

## Decision
- Relay-local state (`Conversation.live_phrase`, `live_asked_at`): 3 words via `secrets.choice` from 30 plain words with no number words or number homophones, so `redact()` never masks the answer. Asked on the first REVIEW reply only.
- Check in code on the next final turn: words in order (extra words allowed), within 20 s. Fail or late: `machine.adjust(sid, {"liveness": 25})`, awaited before the reply is chosen, then publish and alert. The weight is the existing failed-challenge constant.
- If the caller barges in before the phrase is spoken, it is re-asked rather than failed.
- `ws_relay.LIVENESS` exists so tests written before Phase 5 keep their meaning (`tests/conftest.py` turns it off); production leaves it on.
- Not asked in AWAITING_APPROVAL (a caregiver is already deciding) or CONTAINMENT.
- Dashboard: a password-type numeric form posts `PUT /api/safeword`; the digits are read from `FormData`, the form is reset, and nothing is kept in React state.

## Consequences
The phrase is in the assistant history the screener model sees later; it is not secret and carries no PII. A relay reconnect forgets a pending phrase (no penalty).

## STRIDE
- Spoofing: raises the bar for replayed or cloned voices; never sufficient alone, never confers authority.
- Tampering: the model cannot score or skip it; only code compares words.
- Repudiation: the adjustment is published to the dashboard stream.
- Information disclosure: safe-word digits are not stored client-side or rendered; the phrase has no PII.
- Denial of service: asked once, bounded by 20 s; failure only adds a fixed weight.
- Elevation: cannot transfer, hang up or approve anything.
