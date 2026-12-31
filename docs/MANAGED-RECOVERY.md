# Managed state and evidence recovery

## Deployment boundary

The CloudFormation template in `infra/managed-state.yaml` is a candidate for a dedicated household deployment. It creates billable resources. Review the change set, engine availability, quotas, retention policy, budget and cleanup plan before provisioning. It requires a VPC, private subnets spanning at least two zones and distinct backend and vault security groups. Verify routes, DNS, security group ownership and zone placement first. The offline checks inspect deployment policy and SDK request shapes. They cannot validate an AWS account or resource creation.

Use the managed Compose overlay documented in DEPLOY.md. Inject the generated cache secret and WriterHost into a private TLS Redis URL through the deployment secret manager. Keep REQUIRE_MANAGED_STATE=1 on every worker. Use the writer endpoint, never individual node addresses. Require TLS verification and permit INFO replication. Test that the service returns role master and a valid master_replid. Missing information keeps readiness and transfers blocked.

The database uses managed administrator credentials. Provision separate application roles and independent evidence trust roots. Require verify-full TLS with the approved CA. The template does not enable evidence capture. Approve deletion and backup retention policy before storing any real evidence. Review snapshot retention and deletion protection explicitly during teardown.

## Redis failover

1. Pause new routing at ingress and pause transfers before planned maintenance. On an unexpected failure, alert on readiness failures, replication lag, memory pressure and changes of primary. Keep liveness separate.
2. The guard binds managed permits to the writer replication ID. The app drops idle connections to a demoted node on a failed readiness probe. The next connection resolves the writer endpoint again. Configure regular readiness probes for every worker. Automatic command retries are disabled to avoid replaying an ambiguous write.
3. Confirm a single writable primary and healthy replication. Confirm every worker reports ready and the transfer control reports paused. Run the pause command again on the new writer to clear any stale permit. A replicated permit with the wrong replication ID blocks enable until removed.
4. Reconcile provider legs, reserved spending, identity sessions and pending actions independently. Asynchronous replication can lose acknowledged writes. The permit check cannot fence an isolated old writer that still reports itself primary. Never restore a Redis snapshot to resume traffic. Revoke uncertain sessions and discard stale approvals. Only a separate operator decision after reconciliation may reopen transfers.

## PostgreSQL recovery

1. Isolate writers, record the suspected transaction time in UTC and choose a known good earlier timestamp. Confirm the active backup window. Record a baseline of expected evidence digests from outside the database.
2. The manual `scripts/rds_recovery.py` command requires an explicit profile, region, source identifier, a new target beginning with shield-recovery-, an ISO timestamp with offset, a separate deny-all quarantine security group in the source VPC and an explicit billable-restore switch. Review its help offline. Use a role limited to describing the necessary resources and creating the isolated restore. The request uses the immutable source resource ID. The script never switches traffic or deletes resources.
3. A creating response only acknowledges submission. Check the target status and events before retrying. Confirm encryption, TLS settings, subnet isolation, credentials, Multi-AZ placement, retention and backups. Grant only the isolated verifier temporary access. Compare digests, both signatures, household authorization and expiry against the independent checkpoint. Reapply deletions and revocations since the target timestamp before exposing any recovered records.
4. Measure data loss and total recovery time including validation. Keep the original isolated for rollback. Require independent approval for any endpoint change. Prevent simultaneous writers. Remove temporary access and retire the restore under the approved retention policy.

## Repeatable offline drills

Prepare local images tagged `scamshield-failover-check:local` (backend) and `scamshield-vault:local` (vault verifier), plus cached redis:7.4-alpine and postgres:17-alpine. Both PostgreSQL drills mount the current vault source read-only over the cached dependencies. Run these commands from the repository root.

```sh
OFFLINE_DRILL=1 sh scripts/failover_smoke.sh
# To reuse another trusted local backend image with compatible dependencies:
# FAILOVER_TEST_IMAGE=scamshield-backend:latest OFFLINE_DRILL=1 sh scripts/failover_smoke.sh
OFFLINE_DRILL=1 sh scripts/restore_smoke.sh
OFFLINE_DRILL=1 sh scripts/pitr_smoke.sh
python -m pytest tests/test_managed_recovery.py
```

Both Docker drills use disposable internal networks without published ports. Redis promotion is manual with simulated DNS and two independent connection pools. Only the isolated fixture toggles admission. No telephony is attached. PostgreSQL takes a physical backup before the incident exists, archives WAL covering insertion and deletion, stops the source and recovers to the intermediate timestamp. Its timer measures target startup and verification only. Neither drill measures managed-service recovery time.
