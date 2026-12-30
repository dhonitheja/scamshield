"""Disposable local Docker drill using cached Python images. No production configuration."""

import os
import secrets
import tempfile
import time
from contextlib import closing

import httpx

from scripts import release


class DrillStack(release.Stack):
    observed_failure = False

    def check(self, images, client, samples):
        if samples == 6:
            assert self.pair() == images
            self.ports()
            self.observed_failure = client.get(os.environ["OPS_BACKEND"] + "/readyz").status_code == 503
        super().check(images, client, samples)


def main():
    project = "shield-rollback-" + secrets.token_hex(6)
    stack = DrillStack(project, ["compose.rollback-test.yaml"])
    os.environ["OPERATIONS_PROBE_TOKEN"] = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory() as temp:
        os.environ["OPS_DIRECTORY"] = temp
        try:
            stack.compose("up", "--pull", "never", "-d", "--wait")
            previous = stack.pair()
            broken = release.command("image", "inspect", "--format", "{{.Id}}", "python:3.11-slim")
            with closing(release.ops.database()) as db, httpx.Client(trust_env=False, timeout=3) as client:
                stack.ports()
                for _ in range(20):
                    status, safe = release.ops.probe(client)
                    if safe and not any(status.values()):
                        break
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Baseline fixture failed")
                outcome = release.rollout(db, stack, client, project, dict.fromkeys(release.SERVICES, broken))
                assert stack.observed_failure and outcome == "restored" and stack.pair() == previous
                assert db.execute("SELECT name,phase FROM outbox ORDER BY rowid").fetchall() == [
                    ("deployment", "failed"),
                    ("rollback", "restored"),
                ]
                print("PASS rejected broken release, restored both original images, paused, queued alerts")
        finally:
            stack.compose("down", "-v")


if __name__ == "__main__":
    main()
