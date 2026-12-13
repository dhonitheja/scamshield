---
id: "PLAN-009"
title: "Dashboard notice: contained call ends unless Rose is started (FR-015 follow-up)"
type: "implementation-plan"
status: "implemented"
tier: "trivial"
version: "1.0"
created: "2026-12-12"
author: "architect-planner-agent"
change_request: "CS-009 planned FR-015 follow-up (ADR-012 option B): static notice beside the Rose button that a contained call ends after about 45 s unless Rose is started; no countdown, no payload/API change."
addresses_fr: ["FR-013", "FR-015", "FR-011"]
addresses_nfr: []
addresses_us: ["US-013", "US-020"]
constrained_by_adrs: ["ADR-012"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-009: Dashboard notice for the high-risk disconnect window

## Summary
Add one static line beside the Rose button in `dashboard/app/page.js`. It tells the caregiver that a contained call ends in about 45 s by default unless Rose is started. While Rose is on, the line changes to say the Rose time limit ends the call. This closes the CS-009 "Planned changes" item for FR-015 (ADR-012 option B). There is no countdown and no change to the backend, payload, or API.

**Security-Impact: none.** Rationale: static UI text in the dashboard client. It touches no secrets, auth, untrusted input (React escapes text; the line uses no event data except the existing booleans `peak_risk`/`rose_active`), no shell, paths or SQL, no PII, and no dependencies.

## Requirements Addressed
| Req ID | Title | Relevant ACs |
|--------|-------|--------------|
| FR-013 | Next.js caregiver dashboard | FR-013.4 Controls (Rose enabled only at `peak_risk >= 70`; disabled when terminal/busy/not Live) |
| FR-015 | High-risk disconnect | Delay is the only window to start Rose (FR-015.1 text, AC-3, AC-5) |
| FR-011 | Rose containment | Rose deadline governs termination once on |
| US-020 | High-risk caller disconnected | AC-3 (start Rose before the delay passes) |
| US-013 | Dashboard call controls | Rose control |

## ADR Guardrails
| ADR ID | Decision (one line) | How this plan respects it |
|--------|---------------------|---------------------------|
| ADR-012 | Option B: relay-local disconnect timer, default 45 s, `DISCONNECT_DELAY_SECONDS` 5-300; no `disconnect_at` in the snapshot, so no dashboard countdown | Static text only. No countdown, no new payload field. The wording says "by default" because the dashboard does not get the configured delay. |

## ADR Conflicts (if any)
None.

## Security Considerations
none. Rationale: static client-side copy that depends only on two booleans already in the SSE payload. See Summary.

## Source File Changes
### dashboard/app/page.js
- **CS reference:** CS-009
- **Current logic (checked, no change needed):** the Rose button (`:183`) is `disabled={call.peak_risk < 70}` inside the `<fieldset disabled={busy || terminal(call) || connection !== "Live"}>` (`:180`). So it is already enabled while `peak_risk >= 70` and not terminal (and not busy, and Live). Leave it as is.
- **What to change:** right after the `</fieldset>` closing tag (`:185`), still inside `div.card.summary`, add one conditional paragraph. Put it outside the fieldset so it is not greyed out by the fieldset's `disabled`:
  ```jsx
  {call.peak_risk >= 70 && !terminal(call) && <p className="hint" role="note">
    {call.rose_active ? "Rose mode is on. The call ends when the Rose time limit is reached."
                      : "High risk: this call ends automatically after about 45 seconds (default setting) unless you start Rose mode."}
  </p>}
  ```
- **Wording decision:** "about 45 seconds (default setting)" is accurate even when an operator changes `DISCONNECT_DELAY_SECONDS`, and it needs no new payload field. Do not render a number from the client.
- **Rose active:** the payload already has `rose_active` (`events.py:17`) but no Rose deadline, so the line switches to the Rose time-limit text and shows no remaining time. When Rose is stopped, the text goes back to the disconnect line. That is correct, because stopping Rose re-arms a fresh delay (FR-015 AC-5).
- **Functions/classes affected:** `Dashboard` render only.
- **Lines to modify:** about `:185` (insert 3-4 lines).
- **Side effects:** none. Nothing imports `page.js`.

### dashboard/app/globals.css
- **What to change:** add one rule near the `fieldset` rule (`:56`), for example `.hint { margin: .5rem 0 0; font-size: .8rem; color: #60756c; }`. It reuses the muted colour from `.meter small` (`:49`). This is optional: skip it if the unstyled `<p>` looks fine.

## New Test Scenarios
None. The dashboard has no test harness or lint (CLAUDE.md), and this change is static copy behind two existing booleans.

## Docs to update
- `docs/design/component-specs/CS-009-dashboard-client.md`
  - Change the `:30` Controls line to also describe the notice.
  - Change the "Planned changes" FR-015 bullet (`:37`) from planned to implemented (PLAN-009). Note the wording ("about 45 seconds (default setting)") and the Rose-active swap.
  - Add `"FR-015"` to `satisfies_fr`.
  - Bump the version.
- `docs/requirements/functional/FR-013-dashboard-ui.md` FR-013.4: add one sentence. "While `peak_risk >= 70` and the call is not terminal, the UI SHALL show a static notice that the call ends after the disconnect delay (default 45 s) unless Rose is started, or that the Rose time limit ends it while Rose is on." Optionally add AC-3 to match. There is no test (consistent with the `none` test column for FR-013).
- FR-015 and US-020 do not mention a dashboard notice, so leave them unchanged. Optionally add a one-line cross-reference in the FR-015 notes ("dashboard notice: FR-013.4").
- ADR-012 lists "the `page.js` Rose button logic" under negative consequences that "go stale". Optionally append "(addressed by PLAN-009)". Do not change its status.
- CLAUDE.md: no change needed.
- Traceability matrix: no change (FR-013 already maps to `dashboard/app/page.js`).

## Build & Test Verification
- Build command: `cd dashboard && npm run build` (must succeed).
- Test command: `python -m pytest -q`. This should not be affected (no backend change); run it only as a sanity check.
- Expected: the build passes, and the backend suite is unchanged.

## Risk Assessment
- High-impact files: none.
- Backward compatibility: the payload is unchanged.
- Known limitation: the text can be inaccurate if an operator changes the delay. The "default setting" qualifier covers this. A live countdown needs ADR-012 option A (a persisted `disconnect_at`), which was rejected.

## New Requirements (if any)
None. This is an FR-013.4 wording extension, handled in the docs update above.

## As-built (Requirements Sync)
- Shipped as planned: `dashboard/app/page.js` renders `<p className="hint" role="note">` after the controls fieldset when `call.peak_risk >= 70 && !terminal(call)` (Rose-on text when `rose_active`); `dashboard/app/globals.css` has a `.hint` rule (#60756c, 4.93:1 contrast). No payload or API change; Rose button logic unchanged.
- Review: dashboard build ok, backend 185/185.
- Docs updated: CS-009 v1.1 (`satisfies_fr` gains FR-015), FR-013 v1.1 (FR-013.4 notice sentence), ADR-012 consequence note. No new FR/US.
