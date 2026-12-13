# Traceability matrix

Generated from requirement front matter. Regenerate after editing any FR/NFR/US.

## Functional requirements

| FR | Title | Status | User stories | Source | Tests |
|---|---|---|---|---|---|
| [FR-001](functional/FR-001-voice-webhook.md) | Signed voice webhook returns ConversationRelay TwiML | implemented | US-001, US-002 | backend/app/config.py, backend/app/main.py, backend/app/security.py, backend/app/twilio_webhooks.py | tests/test_ws_relay.py |
| [FR-002](functional/FR-002-relay-session.md) | ConversationRelay WebSocket session lifecycle | implemented | US-001, US-002, US-015, US-016 | backend/app/security.py, backend/app/ws_relay.py | tests/test_rose_mode.py, tests/test_ws_relay.py |
| [FR-003](functional/FR-003-verified-reply.md) | Assessment-gated reply selection | implemented | US-003, US-006, US-010, US-011, US-015 | backend/app/personas.py, backend/app/ws_relay.py | tests/test_adversarial.py, tests/test_ws_relay.py |
| [FR-004](functional/FR-004-classifier.md) | Quote-verified scam-signal extraction | implemented | US-003, US-004 | backend/app/classifier.py | tests/test_adversarial.py, tests/test_classifier.py |
| [FR-005](functional/FR-005-risk-scoring.md) | Deterministic risk scoring and bands | implemented | US-005 | backend/app/classifier.py, backend/app/state_machine.py | tests/test_classifier.py, tests/test_state_machine.py |
| [FR-006](functional/FR-006-call-state.md) | Atomic Redis per-call state machine | implemented | US-004, US-005, US-016, US-019 | backend/app/state_machine.py | tests/test_classifier.py, tests/test_state_machine.py, tests/test_ws_relay.py |
| [FR-007](functional/FR-007-transfer-approval.md) | Single-use, short-lived transfer approval bound to callSid | implemented | US-006, US-009, US-010, US-013 | backend/app/state_machine.py | tests/test_adversarial.py, tests/test_state_machine.py, tests/test_twilio_failures.py, tests/test_twilio_webhooks.py |
| [FR-008](functional/FR-008-sms-alerts.md) | Rate-limited caregiver SMS alerts with redacted evidence | implemented | US-007, US-017 | backend/app/state_machine.py, backend/app/twilio_webhooks.py `notify_risk`, backend/app/ws_relay.py | tests/test_adversarial.py, tests/test_twilio_failures.py, tests/test_twilio_webhooks.py |
| [FR-009](functional/FR-009-sms-commands.md) | Inbound caregiver SMS commands HANGUP and APPROVE | implemented | US-008, US-009 | backend/app/twilio_webhooks.py `sms` | tests/test_adversarial.py, tests/test_resource_bounds.py, tests/test_twilio_failures.py, tests/test_twilio_webhooks.py |
| [FR-010](functional/FR-010-call-control.md) | Transfer to fixed senior number and hangup execution | implemented | US-008, US-009, US-010, US-013 | backend/app/twilio_webhooks.py | tests/test_dashboard_api.py, tests/test_resource_bounds.py, tests/test_twilio_failures.py, tests/test_twilio_webhooks.py |
| [FR-011](functional/FR-011-rose-containment.md) | Time-bounded Grandma Rose containment | implemented | US-011, US-013 | backend/app/personas.py, backend/app/state_machine.py, backend/app/ws_relay.py | tests/test_adversarial.py, tests/test_dashboard_api.py, tests/test_disconnect.py, tests/test_rose_mode.py |
| [FR-012](functional/FR-012-dashboard-api.md) | Authenticated SSE event stream and single-use action endpoints | implemented | US-012, US-013, US-014, US-017 | backend/app/dashboard_api.py, backend/app/security.py | tests/test_adversarial.py, tests/test_dashboard_api.py, tests/test_resource_bounds.py |
| [FR-013](functional/FR-013-dashboard-ui.md) | Next.js caregiver dashboard | implemented | US-012, US-013 | dashboard/app/page.js, dashboard/next.config.mjs | dashboard/tests/caregiver-actions.test.jsx, dashboard/tests/next-config.test.js |
| [FR-014](functional/FR-014-status-callback.md) | Twilio call status callback reconciles call state | implemented | US-018 | backend/app/events.py, backend/app/state_machine.py, backend/app/twilio_webhooks.py | tests/test_resource_bounds.py, tests/test_state_machine.py, tests/test_status_callback.py |
| [FR-015](functional/FR-015-high-risk-disconnect.md) | High-risk calls are disconnected automatically | implemented | US-020 | backend/app/state_machine.py (close_message), backend/app/ws_relay.py (disconnect_delay, ALERT_WAIT_SECONDS, end_call, arming rule, finally) | tests/test_disconnect.py, tests/test_state_machine.py, tests/test_twilio_failures.py |

## Non-functional requirements

| NFR | Title | Focus | Status | User stories | Tests |
|---|---|---|---|---|---|
| [NFR-001](nonfunctional/NFR-001-security.md) | Security: signed webhooks, fail-closed auth, LLM without call authority | security | implemented | US-001, US-002, US-004, US-005, US-006, US-008, US-009, US-011, US-013, US-014, US-020 | tests/test_adversarial.py, tests/test_dashboard_api.py, tests/test_disconnect.py, tests/test_state_machine.py, tests/test_twilio_webhooks.py |
| [NFR-002](nonfunctional/NFR-002-privacy.md) | Privacy: redaction on output paths, no recording, no raw transcripts at rest | security | partial | US-001, US-007, US-012, US-017 | tests/test_adversarial.py, tests/test_classifier.py, tests/test_dashboard_api.py, tests/test_twilio_webhooks.py, tests/test_ws_relay.py |
| [NFR-003](nonfunctional/NFR-003-resilience.md) | Resilience: bounded timeouts with fail-closed fallback | quality | implemented | US-003, US-004, US-015, US-020 | tests/test_classifier.py, tests/test_disconnect.py, tests/test_resource_bounds.py, tests/test_rose_mode.py, tests/test_state_machine.py, tests/test_twilio_failures.py, tests/test_ws_relay.py |
| [NFR-004](nonfunctional/NFR-004-resource-bounds.md) | Resource bounds: Redis lifecycle, state TTL, bounded history and input | quality | implemented | US-018, US-019 | tests/test_resource_bounds.py, tests/test_state_machine.py |
| [NFR-005](nonfunctional/NFR-005-latency.md) | Latency: streamed, verified-before-speak replies | quality | planned | US-003, US-010 | tests/test_ws_relay.py |
| [NFR-006](nonfunctional/NFR-006-observability.md) | Observability: structured logs and health endpoint | quality | partial | US-019 | tests/test_observability.py |
| [NFR-007](nonfunctional/NFR-007-maintainability.md) | Maintainability: tests, current docs, lint and CI | quality | partial | US-019 | dashboard/tests/caregiver-actions.test.jsx, dashboard/tests/next-config.test.js, tests/test_adversarial.py, tests/test_classifier.py, tests/test_dashboard_api.py, tests/test_disconnect.py, tests/test_env_example.py, tests/test_observability.py, tests/test_resource_bounds.py, tests/test_rose_mode.py, tests/test_state_machine.py, tests/test_status_callback.py, tests/test_twilio_failures.py, tests/test_twilio_webhooks.py, tests/test_ws_relay.py |
| [NFR-008](nonfunctional/NFR-008-portability.md) | Portability: runtime and dependency matrix | quality | partial | US-012, US-019 | tests/test_state_machine.py |

## User stories

| US | Title | Persona | Status | FRs | NFRs |
|---|---|---|---|---|---|
| [US-001](user-stories/US-001-screen-inbound-call-no-recording.md) | Screen inbound calls without recording | senior living alone | implemented | FR-001, FR-002 | NFR-001, NFR-002 |
| [US-002](user-stories/US-002-reject-forged-twilio-requests.md) | Reject forged or unsigned Twilio requests | operator/deployer | implemented | FR-001, FR-002 | NFR-001 |
| [US-003](user-stories/US-003-verified-screener-replies.md) | Receive replies only after the risk assessment is verified | senior living alone | implemented | FR-003, FR-004 | NFR-003, NFR-005 |
| [US-004](user-stories/US-004-ignore-hallucinated-classifier-signals.md) | Discard hallucinated or stale scam signals | operator/deployer | implemented | FR-004, FR-006 | NFR-001, NFR-003 |
| [US-005](user-stories/US-005-deterministic-risk-bands.md) | Risk scoring drives deterministic bands | family caregiver | implemented | FR-005, FR-006 | NFR-001 |
| [US-006](user-stories/US-006-scam-caller-cannot-gain-authority.md) | Prevent a scam caller from obtaining transfer or hangup authority | scam caller | implemented | FR-003, FR-007 | NFR-001 |
| [US-007](user-stories/US-007-caregiver-receives-risk-sms.md) | Caregiver receives a redacted Review or Urgent SMS alert | family caregiver | implemented | FR-008 | NFR-002 |
| [US-008](user-stories/US-008-caregiver-hangs-up-by-sms.md) | Caregiver ends a call by SMS reply | family caregiver | implemented | FR-009, FR-010 | NFR-001 |
| [US-009](user-stories/US-009-caregiver-approves-transfer-by-sms.md) | Caregiver approves a transfer to the senior by SMS | family caregiver | implemented | FR-007, FR-009, FR-010 | NFR-001 |
| [US-010](user-stories/US-010-legitimate-caller-reaches-senior.md) | Legitimate callers can be connected after approval | legitimate caller | implemented | FR-003, FR-007, FR-010 | NFR-005 |
| [US-011](user-stories/US-011-grandma-rose-containment.md) | Contain a confirmed scammer with time-bounded Grandma Rose | family caregiver | implemented | FR-011, FR-003 | NFR-001 |
| [US-012](user-stories/US-012-dashboard-live-call-view.md) | Watch live calls on the caregiver dashboard | family caregiver | implemented | FR-012, FR-013 | NFR-002, NFR-008 |
| [US-013](user-stories/US-013-dashboard-call-controls.md) | Control calls from the dashboard | family caregiver | implemented | FR-012, FR-013, FR-007, FR-010, FR-011 | NFR-001 |
| [US-014](user-stories/US-014-dashboard-fail-closed-auth.md) | Dashboard API fails closed on missing or wrong credentials | operator/deployer | implemented | FR-012 | NFR-001 |
| [US-015](user-stories/US-015-fail-closed-on-silence-and-timeouts.md) | Calls degrade safely on silence and timeouts | senior living alone | implemented | FR-002, FR-003 | NFR-003 |
| [US-016](user-stories/US-016-reconnect-supersedes-old-session.md) | Reconnected relay supersedes the old session | operator/deployer | implemented | FR-006, FR-002 | none |
| [US-017](user-stories/US-017-redact-sensitive-data-everywhere.md) | Sensitive data is redacted on every output path | senior living alone | partial | FR-008, FR-012 | NFR-002 |
| [US-018](user-stories/US-018-reconcile-call-status-callback.md) | Reconcile call state from Twilio status callbacks | operator/deployer | implemented | FR-014 | NFR-004 |
| [US-019](user-stories/US-019-operate-bounded-observable-service.md) | Operate a bounded, observable service | operator/deployer | implemented | FR-006 | NFR-004, NFR-006, NFR-007, NFR-008 |
| [US-020](user-stories/US-020-high-risk-caller-disconnected.md) | High-risk callers are disconnected automatically | family caregiver | implemented | FR-015 | NFR-001, NFR-003 |

## Link check

All FR↔US links are bidirectional.
