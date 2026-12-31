# Monitoring and guarded releases

## Monitoring and release checks

The private probe must return an uncompressed JSON object of at most 4096 bytes. It must contain exactly six distinct boolean fields, `paused`, `drained`, `capacity`, `budget`, `coach_loss` and `ai_restricted`. Change the monitor and backend contract together before adding fields. A malformed response blocks the release and breaks any pending streak for the four guard alarms. It leaves active alarms open until two consecutive healthy readings arrive.

Deployment and rollback alerts share one delivery queue. If a deployment failure is still awaiting acknowledgement, its rollback notification waits behind it. Other signals can still reach the receiver. When investigating delayed notifications, check the release journal and the actual running images before deciding whether to restore service.

## Install one independent monitor per backend and dashboard pair

Run the monitor outside the containers it observes. Use a separate private state directory and alert destination per pair. Install the constrained Python dependencies under /opt/scamshield and provision an unprivileged scamshield-monitor user. The optional Linux unit is in infra/scamshield-monitor.service. It restarts the monitor on failure and needs no Docker socket. Install it only after adapting paths to the host. Give the release operator access to the same protected local SQLite directory. Keep the monitor account separate from the Docker operator.

Set the following through a secret manager or a root-only /etc/scamshield/monitor.env. Do not commit populated settings.

| Setting | Purpose |
| --- | --- |
| OPS_BACKEND | Exact private backend origin, for example http://127.0.0.1:8000 |
| OPS_DASHBOARD | Dashboard origin, for example http://127.0.0.1:3000 |
| OPERATIONS_PROBE_TOKEN | Independent random URL-safe token of 32–128 characters. Configure the identical value on the backend and in the release process. |
| OPS_WEBHOOK_URL | Dedicated HTTPS alert receiver URL without query parameters or embedded credentials. HTTP is allowed only on loopback for tests. |
| OPS_WEBHOOK_TOKEN | Separate high-entropy receiver bearer token of at least 24 characters. Only the monitor needs this. |
| OPS_DIRECTORY | Persistent private directory for the queue and release journal. The Linux unit uses /var/lib/scamshield-monitor. |

Block /internal/ at public ingress. Do not log request headers or bodies. The operations endpoint returns six aggregate booleans and responds with 404 when disabled or unauthorized. Verify that the dashboard denies unauthenticated API access with 401. Never use the probe token as a caregiver credential.

Run `python -m scripts.operations once` for a single check, `python -m scripts.operations monitor` for continuous monitoring and `python -m scripts.operations test` to enqueue and send a test notification. The latter contacts the configured receiver. Run only one sender per state directory. All three commands can dispatch queued events. Confirm receipt with the on-call team before a pilot.

The monitor checks every ten seconds plus request time. Dashboard authorization failures, exhausted budget, coach loss and AI restriction fire on the first observation. Two consecutive bad observations trigger the other alarms. Two good observations resolve an alarm. A failed private probe leaves previously observed capacity and guard alarms open. Investigate capacity or budget alerts before permitting further transfers. On authentication or privacy failures isolate ingress immediately. During state loss follow MANAGED-RECOVERY.md.

The sender uses a JSON POST containing only service, event, state, timestamp and id. Accept only authenticated requests and deduplicate on Idempotency-Key. A 2xx acknowledges receipt. Redirects are refused. Failures retry from five seconds up to five minutes, preserving order per event across restarts. Monitor the pending count, disk use and missing process heartbeat from an independent host. A local agent cannot report its own complete host outage. Delivery is at least once and requires a functioning receiver.

## Release procedure

This command handles an image-only rollout for **one** Compose project with one backend and one dashboard on a local Docker host. It does not change schemas, infrastructure, credentials, Twilio routing or Redis. Use version-compatible images with the probe already installed. Bootstrap an older deployment under a separately reviewed maintenance procedure. Keep the Compose files and environment unchanged for the entire rollout and rollback window.

1. Close public ingress, pause transfers, verify all provider calls and streams have drained and keep them blocked. The command also checks the transfer guard and occupied slots. These cannot prove every WebSocket is closed.
2. Verify provenance of both new images, preload them, record their local full sha256 image IDs and retain both known-good images. Check disk space. Set OPS_DIRECTORY and OPERATIONS_PROBE_TOKEN for the release operator. Use a trusted local Docker context. Protect the journal, config files and images against modification.
3. Run the following with the actual project and ordered Compose files. Include the managed-state overlay when applicable. No image is pulled or built during the release.

```sh
python -m scripts.release deploy --project "$PROJECT" \
  -f compose.yaml -f compose.production.yaml \
  --backend "$BACKEND_IMAGE_ID" --dashboard "$DASHBOARD_IMAGE_ID" \
  --ingress-closed-and-drained
```

4. The command verifies the baseline and journals the current pair before recreation. After Compose reports healthy it checks both IDs, private port bindings, health, readiness, dashboard access, safety signals, pause and drain six times at three-second intervals. A failure during the swap or observation triggers automatic restoration of both original images and two verification samples. A rolled-back deployment exits unsuccessfully. Check the outbox for deployment and rollback events. The monitor continues after acceptance but does not replace running images outside the guarded window.
5. After a host interruption or an unverified rollback, isolate the deployment and run the same command with `recover` instead of `deploy`, omitting both image flags. Use the identical project, files, state directory and environment. Unverified recovery retains the journal and blocks a new release. Escalate if recovery fails. Neither success nor recovery opens ingress or enables transfers.

## Network preflight

Before any deployment or recovery, the release command checks the combined Compose configuration without loading service environment files. Backend port 8000 and dashboard port 3000 each require exactly one TCP mapping on 127.0.0.1. Omit network_mode. Every verification sample checks all published bindings on the running containers. Extra mappings, including a second address on the same port, block acceptance. If preflight fails during recovery, keep ingress closed and restore the reviewed Compose files before retrying. Never publish Redis to resolve a failed health check.

## Offline proof

Run `python -m pytest tests/test_operations.py` for synthetic alarm transitions, local HTTP delivery, retries, restart and rollback cases. Cache python:3.13-slim and python:3.11-slim locally and run `python -m scripts.rollback_smoke`. This uses a unique disposable project with random host-loopback ports and synthetic HTTP responders. The intentionally unhealthy candidate returns 503. The drill checks restoration of both original IDs and queued notifications. No real provider, external receiver or production deployment is required.
