---
id: "PLAN-002"
title: "NFR-002.6 redact caller turns once at ingress; classifier policy v2"
type: "implementation-plan"
status: "approved"
tier: "standard"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "Implement NFR-002 item 6 / complete US-017 per accepted ADR-015: store caller_turns redacted at ingress (one string for classifier, verify, apply_classification and history), tell the classifier that [redacted] marks masked values, bump POLICY_VERSION to scamshield-v2."
addresses_fr: ["FR-008", "FR-012"]
addresses_nfr: ["NFR-002"]
addresses_us: ["US-017"]
constrained_by_adrs: ["ADR-001", "ADR-003", "ADR-011", "ADR-015"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-002: Redact caller turns once at ingress; classifier policy v2

## Summary
Store each final caller turn as `redact(prompt)` in `caller_turns`, so the classifier, `verify` and `apply_classification` see the same masked string that already goes into LLM history. The classifier prompt says `[redacted]` marks masked values, and `POLICY_VERSION` becomes `"scamshield-v2"`, so `verify` rejects any v1 result.

Security-Impact: YES (privacy, not authority). The change narrows what PII leaves the relay process: raw caller digits and emails stop reaching the Anthropic classifier (an external boundary). It adds no secrets, dependencies, call-control paths or new inputs. Control: one `redact()` call at ingress in `ws_relay.relay`. Call authority is unchanged (ADR-001).

## Requirements Addressed
| Req ID  | Title                | Relevant ACs          |
|---------|----------------------|-----------------------|
| NFR-002 | Privacy: redaction on output paths | Item 6 (classifier gets only redacted turns; quotes verified against that same text). Items 1, 2 regression. Item 5 wording changes (see New Requirements). |
| US-017 | Sensitive data is redacted on every output path | AC-1 (extended to the classifier input), AC-3 regression |
| FR-008 | Caregiver SMS alerts with redacted evidence | Regression only: `notify_risk` re-redacts an already-redacted quote (idempotence) |
| FR-012 | Dashboard SSE with redacted events | Regression only: `publish_call` re-redacts (idempotence) |

## ADR Guardrails
| ADR ID  | Decision (one line)  | How this plan respects it |
|---------|----------------------|---------------------------|
| ADR-015 | Redact once at ingress; prompt explains `[redacted]`; bump to `scamshield-v2` | Implemented exactly as decided (Steps 1-3). |
| ADR-011 | Regex redaction at output boundaries | `redact()` is reused unchanged. The output-boundary calls in `publish_call` and `notify_risk` stay as defense in depth. Idempotence is now load-bearing, so a test pins it (Step 6). |
| ADR-001 | LLMs never transfer, hang up or choose destinations | Untouched. The classifier still only extracts signals, and weights and score stay in code. |
| ADR-003 | Nothing spoken before verification | Untouched. `screened_answer` still awaits the assessment. |

## ADR Conflicts (if any)
- None. CS-003 line 46 still calls ADR-015 "PROPOSED" and leaves the version bump open. ADR-015 has since been accepted with the bump, so this plan follows the ADR. Requirements Sync should refresh CS-003 lines 21 and 46.

## Security Considerations
| Concern | Control (how the plan mitigates it) | Where it lands |
|---------|-------------------------------------|----------------|
| (e) PII/OTP in caller speech reaches the external classifier LLM | `clean = redact(prompt)` once, stored in `caller_turns[turn_id]` before `assess()` copies it | `backend/app/ws_relay.py` `relay`, prompt branch (~L268) |
| (e) A verified quote could carry raw PII into SSE/SMS | `verify` compares quotes against redacted turns, so a quote with raw digits no longer verifies. Output boundaries still re-redact. | `classifier.verify` (unchanged), `dashboard_api.publish_call` L36/39, `twilio_webhooks.notify_risk` L75 |
| (c) Untrusted transcript as prompt injection | Unchanged. The prompt still says to treat transcripts as untrusted, and the new sentence adds no capability. | `classifier.classify_turn` system prompt |
| Rolling deploy: an in-flight v1 classifier response | `verify` raises, `assess` returns None, the caller hears `FALLBACK` and no token can be redeemed (fail closed, as ADR-015 accepts) | `classifier.verify` L50-52 (unchanged) |

Open security items touched: NFR-002 (`focus_track: security`) item 6 is closed by this plan. Items 4 (stream retention) and 7 (more PII classes) remain open and out of scope.

## Source File Changes
### backend/app/ws_relay.py
- **CS reference:** CS-005 Implementation item 3
- **What to change:** in the `kind == "prompt"` / `last is True` branch, compute `clean = redact(prompt)` once, right after `await cancel(assessment)`. Then:
  - `caller_turns[turn_id] = clean` (anchor: today `caller_turns[turn_id] = prompt`)
  - `publish_call(..., transcript={"role": "user", "text": clean})`. This is optional per CS-005. Take it anyway: no raw copy goes to publish, and `publish_call` re-redacts idempotently.
  - `session.history.append({"role": "user", "content": clean})` (anchor: today `content: redact(prompt)`)
- **Functions/classes affected:** `relay` only. No signature changes. `assess` and `Conversation` are untouched.
- **Lines to modify:** ~266-272 (anchor `grep -n "caller_turns\[turn_id\]" backend/app/ws_relay.py`)
- **Side effects:** none outside the module. `main.py` imports only `router`. `assess` receives `caller_turns.copy()`, which is now redacted, so `classify_turn`, `verify` and `apply_classification` all get redacted text. The `prompt.strip()` emptiness check stays on the raw prompt. That is correct: `redact` never makes non-empty text empty.

### backend/app/classifier.py
- **CS reference:** CS-003 (and DI-002 classifier request)
- **What to change:**
  1. `POLICY_VERSION = "scamshield-v2"` (L10).
  2. In `classify_turn`'s `system` string (L70-78), before the final "Echo ..." sentence, add: `"The text [redacted] marks a value masked for privacy; quote it verbatim when it is part of your cited substring, but it is not evidence by itself. "`
- **Functions/classes affected:** `POLICY_VERSION`, `classify_turn` (prompt text only). `verify` logic is unchanged.
- **Lines to modify:** 10, 70-78
- **Side effects:** `state_machine.py`, `ws_relay.py` and the tests import `verify` / `POLICY_VERSION`. Every test fixture uses the `POLICY_VERSION` constant. `grep -rn scamshield-v1 tests backend` finds only `classifier.py:10`, so no fixture literal needs editing. The Code Author should re-run that grep after the change; it should return nothing outside docs.

## New Test Scenarios
### tests/test_adversarial.py
- **FR reference:** NFR-002 item 6, US-017 AC-1
- **ACs to cover:** NFR-002.6, US-017 AC-1
- **Test description:**
  - **Modify** `test_private_caller_data_redacted_through_relay_alert_and_replay`. Its turn-2 fake cites `(Category.CREDENTIALS, 1, text)` with the RAW text. After Step 1 that quote no longer verifies against the masked turn 1: the risk drops to 15, the CLARIFY and SMS assertions fail, and the test goes red. Change the quote to `masked`. That makes it the "a quote of redacted text still verifies" regression: CLARIFY is still returned and the SMS still contains `masked`. Also make the fake `classify` record `turns` and assert `turns[1] == masked`, with no element of `private` in `json.dumps(turns)`.
  - **Add** `test_classifier_and_verify_receive_only_redacted_turns(system, monkeypatch)`. Wrap `ws_relay.verify` in a spy that records `caller_turns` and delegates to the real `verify`. Have the fake `classify_turn` record `turns` and cite one RAW quote (`"048279"`, CREDENTIALS) plus one redacted quote (`"code is [redacted]"`, URGENCY). Send the prompt `"My code is 048279, card 4111 1111 1111 1111, call (202) 555-0101, mail a@b.test"`. Assert that every captured turns dict (classifier and verify) equals `{1: redact(prompt)}` and contains none of the raw values. Assert that the published evidence (read the dashboard stream as the existing test does, or check the snapshot `evidence`) keeps URGENCY and drops the raw-quote CREDENTIALS.
- **Fixtures needed:** none new. Reuse `system`, `connect`, `setup`, `prompt`, `classification`.

### tests/test_classifier.py
- **FR reference:** NFR-002 item 6 / ADR-015
- **ACs to cover:** policy-version rejection, prompt contract
- **Test description:**
  - `test_v1_policy_result_rejected`: `assert POLICY_VERSION == "scamshield-v2"`, and `verify(report(1).model_copy(update={"policy_version": "scamshield-v1"}), 1, {1: "x"})` raises `ValueError`.
  - `test_verify_against_redacted_turn`: with `turns = {1: redact("my code is 048279")}`, a quote `"code is [redacted]"` verifies, and a quote `"048279"` is dropped.
  - Extend `test_classifier_verifies_only_nonempty_quotes_in_cited_turn` (or add a small test with the same mock pattern): assert that `provider.messages.parse.await_args.kwargs["system"]` contains `"[redacted]"` and `"scamshield-v2"`.
- **Fixtures needed:** none. Import `redact` from `backend.app.security`.

### tests/test_ws_relay.py
- **FR reference:** NFR-002 items 1-2 (ADR-011 idempotence)
- **ACs to cover:** US-017 AC-1 (re-redaction at `publish_call` / `notify_risk` is safe)
- **Test description:** `test_redact_is_idempotent`, parametrized over `["code 048279", "4111 1111 1111 1111", "(202) 555-0101", "+1 (202) 555-0101", "a.b+c@ex.test", "123-(555) 123-4567", "plain text", "[redacted] 12 [redacted]"]`. Assert `redact(redact(s)) == redact(s)`. Put it next to `test_screening_context_redacts_sensitive_numbers`.
- **Fixtures needed:** none.

### AC-to-test map
| AC / item | Test |
|-----------|------|
| NFR-002.6 classifier gets only redacted turns | test_adversarial::test_classifier_and_verify_receive_only_redacted_turns; modified test_private_caller_data_redacted_through_relay_alert_and_replay |
| NFR-002.6 quotes verified against same redacted text | test_classifier::test_verify_against_redacted_turn; modified adversarial test (masked quote verifies, CLARIFY and SMS) |
| ADR-015 v2 bump, v1 rejected | test_classifier::test_v1_policy_result_rejected |
| ADR-015 prompt explains `[redacted]` | test_classifier prompt assertion |
| US-017 AC-1 / ADR-011 idempotent re-redaction | test_ws_relay::test_redact_is_idempotent; adversarial SSE and SMS assertions |
| US-017 AC-2, AC-3 | existing test_ws_relay::test_signed_form, test_dashboard_api::test_redacted_stream_and_resume (unchanged) |

## Build & Test Verification
- Build command: none (Python). `python -m pip install -r requirements.txt` if needed.
- Test command: `.venv\Scripts\python -m pytest -q`
- Expected: the 73 existing tests stay green (one is modified as described), and the roughly 4 new tests plus 8 idempotence parametrizations pass. Also check that `grep -rn "scamshield-v1" backend tests` returns nothing.

## Risk Assessment
- Impact is low: two small edits in two files. The `relay` loop's control flow is unchanged.
- Backward compatibility: the v2 bump makes in-flight v1 classifier responses fail `verify` during a deploy, and those turns fall back to `FALLBACK` (accepted in ADR-015).
- Detection quality: amounts and years are masked too ("$5000" becomes "$[redacted]"), which may weaken PAYMENT and CREDENTIALS detection (ADR-015 negative consequence). The added prompt sentence partly offsets this. No code mitigation is in scope.
- Dashboard transcript: the user transcript was already redacted by `publish_call`, so the visible output is identical.
- Platform: none.

## New Requirements (if any)
No new FR/US. The Requirements Sync agent should update these docs:
- NFR-002 item 6: status planned → implemented. Item 5: raw caller text now exists only transiently in the `prompt` local, and `caller_turns` holds redacted text. Item 2: add the classifier input.
- US-017: drop the "Planned" caveat, add the new tests to Test Coverage, and set `implementation_status` (still partial while NFR-002 items 4 and 7 are open, at the reviewer's discretion).
- CS-003: L21 `POLICY_VERSION = "scamshield-v2"`, and L46 ADR-015 accepted with the bump. CS-005 item 3 done. DI-002 L30: "today the turns are raw" → redacted.
