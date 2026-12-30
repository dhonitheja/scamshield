# Release and recovery

See [monitoring, alert delivery and automatic rollback](OPERATIONS.md) for the independent monitor and guarded Compose release procedure.

See [managed failover and point-in-time recovery](MANAGED-RECOVERY.md) for the AWS template, quarantine procedure and offline promotion and WAL replay drills.

See the [temporary AWS staging report](STAGING-VALIDATION.md) for the tested failure modes, cleanup evidence and remaining release gates.

Keep the public route disabled until every applicable gate has recorded evidence for the exact release. The local Compose deployment is single-host. A restart test does not demonstrate multi-zone availability.

## Before a pilot

| Owner | Evidence required | Stop condition |
| --- | --- | --- |
| Engineering | Green backend, dashboard, dependency, container, isolation, load and recovery checks for the candidate commit | Missing check or unresolved regression |
| Identity administrator | Real MFA login, session revocation, wrong-household rejection and rotated signing secret on staging | Direct access bypasses gateway |
| Operations | Two independently scheduled app replicas across zones, trusted proxy peer list, authenticated private Redis with failover, alert delivery and provider spend limits | Single point of failure or unverified alert |
| Security reviewer independent of the implementation | Review identity, authorization, call routing, AI boundaries, sensitive data flows and retention. Record findings and retest fixes | Unresolved critical or high severity issue |
| Privacy owner | Region-specific consent and retention decisions. Keep evidence capture disabled unless the independent vault gate passes | Unapproved storage or routing |
| Pilot coordinator | Explicit live-test approval, budget, consent, verified destinations and native-speaker checks for each enabled language | Missing consent, missed exit or private audio heard by caller |

## Recovery drill

1. Run `sh scripts/production_smoke.sh`, `sh scripts/managed_state_smoke.sh` and the offline media tests in DEPLOY.md. Check the two replicas independently. During Redis loss each should return 200 for liveness and 503 for readiness. Remove unready instances from traffic. Confirm both return 200 for readiness after recovery and verify the manual pause. The media test terminates a worker. Keep test fixtures separate from live credentials.
2. On staging, remove one healthy replica from service, drain its connections and verify new synthetic calls reach another replica. Check readiness, room isolation and expired media leases. A lost WebSocket can interrupt an existing call. Do not infer call completion from HTTP health.
3. Pause transfers before a planned state failover. For unplanned loss, block new routing at the provider. Confirm active legs through the provider and disconnect unsafe bridges. Reconcile spending. Never restore stale permits, transfer tokens or call state from backup. Check for stale replicated permits after failover.
4. Restore persistent evidence only to an isolated destination. Verify signatures against independently retained trust roots, expiry, deletion and owner authorization. Record actual time to restore and data loss. Never use live calls for this drill.
5. Verify the operator pause, dashboard identity, test alerts and containment before allowing fresh approvals. Record timestamps, affected services and corrective actions without raw caller data.

## Controlled release

Build immutable images, record their digests and retain the previous tested pair. Start with an isolated synthetic household, then one explicitly approved pilot. Keep separate state and destinations. Stop for any unauthorized transfer, cross-call audio, loss of exit control, leaked data, unconfirmed containment or exhausted allowance. Pause, isolate the affected cohort and drain active calls before swapping back to the last verified images. Do not roll back to a version that ignores the pause. Recheck all safety controls before widening access.

## Vault gate

The supplied vault remains synthetic-only. Before enabling capture, provision independently managed signing credentials and trust roots, encrypted transport and storage, authenticated owner-specific access, separate queue and database roles, audited rotation and revocation, external integrity checkpoints, and scheduled deletion including backup retention. Require a successful restore and rejected cross-owner export. Neither the lab keys nor the lab owner are acceptable production identities.
