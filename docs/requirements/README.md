# ScamShield requirements

These requirements describe ScamShield 0.2.0 as built. They were taken from the code and checked against `IDEA.md`, which is the authoritative spec. Each file has a front matter `status: accepted` and an `implementation_status` of `implemented`, `partial` or `planned`.

| Folder | Contents | Count |
|---|---|---|
| [functional/](functional/) | FR-001 to FR-015: what the system does | 15 |
| [nonfunctional/](nonfunctional/) | NFR-001 to NFR-008: security, privacy, resilience, resources, latency, observability, maintainability, portability | 8 |
| [user-stories/](user-stories/) | US-001 to US-020: senior, caregiver, legitimate caller, scam caller (abuse), operator | 20 |

- [traceability-matrix.md](traceability-matrix.md) links each requirement to its stories, source files and tests. It is generated from front matter.
- [review-checklist.md](review-checklist.md) records the Define-phase gate and the decisions still open.
- `sdlc-metadata.yml` holds the SDLC phase state. Only the state script writes it.

## Planned work

- FR-015: High-risk auto-disconnect. Implemented (PLAN-001).
- FR-014: the `/twilio/status` callback reconciles call state. Implemented (PLAN-003).
- NFR-003 items 6-7: Twilio REST failure handling and alert claim release. Implemented (PLAN-004, ADR-014); known gap: an Urgent SMS whose send failed is lost if the caller goes silent before another assessed turn.
- NFR-004: shared Redis lifecycle, a TTL on call state, bounded history, prompt cap and bounded WATCH retries. Implemented (PLAN-005, ADR-016); US-019 is implemented (AC-3 health/logs in PLAN-006, AC-4 CI in PLAN-007).
- NFR-005: a latency target.
- NFR-006: logging and a health endpoint. Items 1-2 implemented (PLAN-006, ADR-017); item 3 metrics deferred.
- NFR-007: CI, lint, types, `pyproject.toml` and `.env.example` implemented (PLAN-007, ADR-018); item 6 adversarial tests implemented (PLAN-008); 189 backend tests and 8 dashboard tests after PLAN-010. Known redaction gaps: comma/slash-separated and spoken-word digits.

## Scope decisions at Define sign-off (2026-12-11)

- Added: FR-015 / US-020, which disconnects calls automatically at High risk (70+) unless Rose is active. Implemented in PLAN-001 (Develop run 1).
- Added: NFR-002 item 6. The classifier receives redacted caller turns, and quotes are verified against that redacted text. Implemented in PLAN-002 (Develop run 2).
- Out of scope: Low-band message capture, and an LLM-driven clarify mode for the Medium band (the fixed clarify sentence stays).
