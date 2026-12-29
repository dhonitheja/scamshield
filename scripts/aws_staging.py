"""Temporary AWS staging drill. Requires a dedicated AWS profile and explicit cost approval."""

import argparse
import io
import json
import secrets
import time
import zipfile
from contextlib import ExitStack
from pathlib import Path

import boto3
from botocore.exceptions import ClientError


def archive():
    files = [
        "Dockerfile",
        ".dockerignore",
        "requirements.txt",
        "constraints.txt",
        "requirements-vault.txt",
        "compose.yaml",
        "compose.production.yaml",
        "compose.production-test.yaml",
        "compose.tls-test.yaml",
        "compose.managed-state.yaml",
        "compose.restore-test.yaml",
        "scripts/production_smoke.sh",
        "scripts/managed_state_smoke.sh",
        "scripts/restore_smoke.sh",
        "scripts/restore_fixture.py",
        "dashboard/Dockerfile",
        "dashboard/package.json",
        "dashboard/package-lock.json",
        "dashboard/next.config.mjs",
        "dashboard/tsconfig.json",
        "dashboard/css.d.ts",
        "dashboard/.dockerignore",
        "backend/vault/Dockerfile",
    ]
    for folder, ext in [
        ("backend/app", "py"),
        ("backend/vault", "py"),
        ("dashboard/app", "js"),
        ("dashboard/app", "jsx"),
        ("dashboard/app", "css"),
    ]:
        files.extend(str(p.as_posix()) for p in Path(folder).rglob("*." + ext))
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name in files:
            path = Path(name)
            if path.is_symlink() or not path.resolve().is_relative_to(Path.cwd()):
                raise ValueError("Unexpected staging path")
            z.write(path, name)
    return data.getvalue()


def wait(builds, ident):
    deadline = time.monotonic() + 1500
    previous = ""
    while time.monotonic() < deadline:
        result = builds.batch_get_builds(ids=[ident])["builds"][0]
        phase = result["currentPhase"]
        if phase != previous:
            print("AWS stage", phase, flush=True)
            previous = phase
        if result["buildStatus"] != "IN_PROGRESS":
            print("Result", result["buildStatus"], flush=True)
            return result
        time.sleep(10)
    builds.stop_build(id=ident)
    raise TimeoutError("Build deadline")


def deploy():
    name = "scamshield-staging-" + secrets.token_hex(6)
    print("Disposable project", name, flush=True)
    payload = archive()
    session = boto3.Session(region_name="us-east-1")
    s3, iam, logs, builds = [session.client(service) for service in ["s3", "iam", "logs", "codebuild"]]
    account = session.client("sts").get_caller_identity()["Account"]
    group = "/aws/codebuild/" + name
    tags = [{"Key": "Purpose", "Value": "ScamShieldTemporaryStaging"}]
    with ExitStack() as cleanup:
        s3.create_bucket(Bucket=name)
        cleanup.callback(s3.delete_bucket, Bucket=name)
        s3.put_public_access_block(
            Bucket=name,
            PublicAccessBlockConfiguration=dict(
                BlockPublicAcls=True, IgnorePublicAcls=True, BlockPublicPolicy=True, RestrictPublicBuckets=True
            ),
        )
        s3.put_object(Bucket=name, Key="source.zip", Body=payload, ServerSideEncryption="AES256")
        cleanup.callback(s3.delete_object, Bucket=name, Key="source.zip")
        logs.create_log_group(logGroupName=group)
        cleanup.callback(logs.delete_log_group, logGroupName=group)
        trust = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "codebuild.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                    "Condition": {
                        "StringEquals": {
                            "aws:SourceAccount": account,
                            "aws:SourceArn": f"arn:aws:codebuild:us-east-1:{account}:project/{name}",
                        }
                    },
                }
            ],
        }
        role = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust), Tags=tags)["Role"]
        cleanup.callback(iam.delete_role, RoleName=name)
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetBucketLocation", "s3:GetBucketAcl"],
                    "Resource": "arn:aws:s3:::" + name,
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                    "Resource": "arn:aws:s3:::" + name + "/source.zip",
                },
                {
                    "Effect": "Allow",
                    "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                    "Resource": f"arn:aws:logs:us-east-1:{account}:log-group:{group}:*",
                },
            ],
        }
        iam.put_role_policy(RoleName=name, PolicyName="Stage", PolicyDocument=json.dumps(policy))
        cleanup.callback(iam.delete_role_policy, RoleName=name, PolicyName="Stage")
        commands = [
            "docker compose version",
            "sh scripts/production_smoke.sh",
            "sh scripts/managed_state_smoke.sh",
            "sh scripts/restore_smoke.sh",
        ]
        spec = {"version": "0.2", "phases": {"build": {"commands": commands}}}
        time.sleep(12)
        builds.create_project(
            name=name,
            source={"type": "S3", "location": name + "/source.zip", "buildspec": json.dumps(spec)},
            artifacts={"type": "NO_ARTIFACTS"},
            environment={
                "type": "LINUX_CONTAINER",
                "image": "aws/codebuild/standard:7.0",
                "computeType": "BUILD_GENERAL1_MEDIUM",
                "privilegedMode": True,
            },
            timeoutInMinutes=20,
            queuedTimeoutInMinutes=5,
            serviceRole=role["Arn"],
            tags=[{"key": "Purpose", "value": "ScamShieldTemporaryStaging"}],
            logsConfig={"cloudWatchLogs": {"status": "ENABLED", "groupName": group}},
        )
        cleanup.callback(builds.delete_project, name=name)
        job = builds.start_build(projectName=name)["build"]["id"]
        try:
            result = wait(builds, job)
        except BaseException:
            builds.stop_build(id=job)
            raise
        stream = result.get("logs", {}).get("streamName")
        if stream:
            lines = logs.get_log_events(logGroupName=group, logStreamName=stream, startFromHead=False)["events"]
            for event in lines:
                msg = event["message"].strip()
                if msg.startswith(("PASS ", "Restore and verification seconds:", "Docker Compose version")):
                    print(msg[:140])
            if result["buildStatus"] != "SUCCEEDED":
                for event in lines[-36:]:
                    msg = event["message"].strip()
                    if any(
                        k in msg.lower()
                        for k in ["error", "denied", "failed", "unknown", "cannot", "not found", "limit", "invalid"]
                    ):
                        print(msg.replace(account, "[account]")[:190])
        if result["buildStatus"] != "SUCCEEDED":
            raise SystemExit("Staging checks failed")
    print("AWS project, log group, source and role teardown completed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--temporary-aws", action="store_true", required=True)
    cli.parse_args()
    try:
        deploy()
    except ClientError as exc:
        print("AWS request failed:", exc.operation_name, exc.response["Error"]["Code"])
        raise SystemExit(1) from None
