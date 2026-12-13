# Architecture Decision Records

| ADR | Title | Status | Supersedes | Satisfies NFR |
|-----|-------|--------|------------|---------------|
| [ADR-001](ADR-001-deterministic-routing-zero-llm-authority.md) | Deterministic routing with zero LLM authority | accepted | - | NFR-001 |
| [ADR-002](ADR-002-redis-watch-multi-state.md) | Redis WATCH/MULTI optimistic transactions with hash-tagged JSON snapshot | accepted | - | NFR-001, NFR-003 |
| [ADR-003](ADR-003-assessment-gated-replies.md) | Assessment-gated replies with fixed lines and fail-closed fallback | accepted | - | NFR-001, NFR-003, NFR-005 |
| [ADR-004](ADR-004-quote-verified-classifier.md) | Quote-verified, strict-schema classifier output | accepted | - | NFR-001, NFR-003 |
| [ADR-005](ADR-005-fixed-weights-sticky-peak.md) | Fixed category weights, sticky peak and bands | accepted | - | NFR-001 |
| [ADR-006](ADR-006-hashed-single-use-credentials.md) | Credentials stored only as SHA-256 digests, TTL-bound and single-use | accepted | - | NFR-001, NFR-002 |
| [ADR-007](ADR-007-sms-command-codes.md) | SMS command codes and claim-before-send alerts | accepted | - | NFR-001, NFR-003 |
| [ADR-008](ADR-008-rose-cumulative-deadline.md) | Rose containment as a persisted cumulative 600 s budget | accepted | - | NFR-001, NFR-003 |
| [ADR-009](ADR-009-dashboard-sse-redis-stream.md) | Dashboard SSE over a Redis stream with fetch and Bearer auth | accepted | - | NFR-001, NFR-004, NFR-008 |
| [ADR-010](ADR-010-signature-validation-public-base-url.md) | Twilio signature validation against PUBLIC_BASE_URL | accepted | - | NFR-001 |
| [ADR-011](ADR-011-regex-redaction-at-boundaries.md) | Regex redaction at output boundaries | accepted | - | NFR-002 |
| [ADR-012](ADR-012-high-risk-disconnect-timer.md) | FR-015 high-risk disconnect timer: mechanism and delay | accepted | - | NFR-001, NFR-003 |
| [ADR-013](ADR-013-status-callback-reconcile.md) | Twilio status callback reconciles call state (FR-014) | accepted | - | NFR-003 |
| [ADR-014](ADR-014-twilio-rest-failure-handling.md) | Twilio REST failure handling and alert claim release | accepted | - | NFR-003 |
| [ADR-015](ADR-015-classifier-input-redaction.md) | Redact once at ingress for classifier input | accepted | - | NFR-002 |
| [ADR-016](ADR-016-resource-bounds.md) | Resource bounds: Redis lifecycle, state TTL, bounded retries and input | accepted | - | NFR-004 |
| [ADR-017](ADR-017-observability.md) | Structured JSON logs and health endpoints | accepted | - | NFR-006, NFR-002 |
| [ADR-018](ADR-018-tooling-and-ci.md) | Tooling: pyproject, Ruff, mypy, CI, env example | accepted | - | NFR-007, NFR-008 |

No ADR is superseded or deprecated. ADR-012 (accepted 2026-12-11, implemented in PLAN-001) supersedes the "contain indefinitely" behavior noted in ADR-001 and ADR-008 (those ADRs stay accepted; their other content is unchanged).

## Writing a new ADR

Copy the frontmatter and sections of any existing ADR, take the next free number, and write one decision per file in the five-section format of Michael Nygard, "Documenting Architecture Decisions" (2011): Title, Status, Context, Decision, Consequences. Status is `proposed` until a human accepts it; record decisions already embodied in code as `accepted` with an `evidence` tag. To replace a decision, write a new ADR with `supersedes: [ADR-OLD]` and set the old one to `status: superseded` with `superseded_by`.
