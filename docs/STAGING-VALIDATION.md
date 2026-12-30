# Temporary staging validation

The drill used source revision `7cfc4f2` plus the staging scripts in this workspace. It ran in AWS us-east-1 with synthetic identities and one generated incident. No public application URL, live telephony, recording, customer data, or production signing keys were used.

## Results

| Check | Observation | Boundary |
| --- | --- | --- |
| Cloud runtime | A temporary on-demand Linux CodeBuild job passed all three suites. The job took approximately three minutes. | Two app replicas on a single build host. No cross-zone failover or managed database promotion. |
| Authentication | Cognito required software token enrollment, withheld a session on password alone, accepted a fresh authenticator code, and rejected the access token after global sign-out. | Synthetic admin-created user. No SMS or email. |
| Dashboard | A simulated gateway passed a valid caregiver assertion. Missing MFA, wrong household, wrong role and expired assertions were rejected. | The test checked Cognito and the application assertion boundary separately. No production gateway or browser sign-in flow was deployed. |
| State | Both replicas rejected traffic readiness during Redis loss while staying live. Readiness returned after restart. TLS rejected the wrong hostname and incorrect password. | Redis ran inside the staging network. Transfers stayed paused. |
| Recovery | The original PostgreSQL container stopped before a data-only backup was restored into a second initialized instance. One of one records matched byte for byte. Both signatures verified using separately retained public keys. Wrong-owner reads failed, and only expired data was purged. | Restore plus verification took one second in AWS and three seconds locally, excluding provisioning and backup. This tiny sample does not establish a production RTO or RPO. |
| Cleanup | Verified absence of the temporary project, log group, source bucket, build role and user pool. Removed local staging containers and networks. | AWS billing and administrative history may remain. Actual billed costs must be checked after posting. |

## Reproducing the tests

From the repository root, use Docker Compose, Python, OpenSSL and a POSIX shell. Use a clean checkout and review the source bundle before any upload. Keep the application fixtures on Docker internal networks with no published ports.

```sh
sh scripts/staging.sh up
sh scripts/staging.sh status
sh scripts/restore_smoke.sh
sh scripts/staging.sh down
```

The restore drill creates disposable PostgreSQL servers with temporary storage and a synthetic trust checkpoint. Never connect it to a live database. The staging command uses the dedicated Compose project name `scamshield-staging`.

The AWS scripts are manual, billable operations requiring a separate staging profile, boto3 and the repository's development dependencies. Confirm the target account and budget before each new run. They use us-east-1. Run `python scripts/staging_mfa.py --temporary-aws` while the local staging stack is up. Run `python scripts/aws_staging.py --temporary-aws` for the private source upload and CodeBuild drills. The AWS build uses Docker privileges and a short-lived role restricted to reading one source archive and writing its own logs. Never run unreviewed source. The three cloud suites are production smoke, Redis TLS recovery and PostgreSQL restore.

Both AWS scripts perform cleanup on normal completion and handled failures. An interrupted workstation or credential expiry can interrupt cleanup. Retain the generated project and pool names until removal is independently confirmed. Stop any outstanding build before deleting its project, inline role policy, role, source object, bucket and log group. Remove the temporary user pool and check the staging account for residual resources. Never infer successful cleanup from a build exit code alone.

## Remaining release gates

The CI image job runs the production smoke test, Redis TLS outage test and synthetic PostgreSQL restore. The restore starts with an empty destination, stops the source before import and checks exact evidence bytes, both signatures, household isolation and retention. Its timer covers import and verification only. Record full recovery time separately for a managed restore.

Before accepting a gateway, exercise the following through the deployed dashboard with synthetic accounts. Keep transfers paused throughout.

| Scenario | Required result |
| --- | --- |
| Valid caregiver session with MFA and one authorized household | Operations returns 200 and paused |
| Blank subject, malformed authentication methods, multiple audiences or wrong household | Operations returns 401 |
| Browser supplies its own identity header without a session | Gateway strips the header and denies access |
| Sign out or remove caregiver membership during a session | Gateway denies new requests, stops renewal and existing streams close by assertion expiry |
| Identity provider or membership service unavailable | No new assertions or dashboard access |

Record timestamps, status codes and stream closure times only. Keep tokens, session cookies and household identifiers out of reports.

Validate a real identity gateway issuing assertions from verified Cognito sessions, revoked sessions and household membership. Exercise a dedicated multi-zone environment with managed Redis failover, managed PostgreSQL point-in-time restore, independently protected vault keys and realistic data volumes. Confirm monitoring, alert delivery, rollback and external security review before any live pilot. See [production recovery](PRODUCTION-RECOVERY.md).
