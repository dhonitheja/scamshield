import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from pathlib import Path

import boto3
import pytest
import yaml
from botocore.stub import Stubber
from redis.exceptions import RedisError

from backend.app import main, state_machine, transfer_guard

from scripts.rds_recovery import restore


@pytest.mark.parametrize("info", [{"role": "slave"}, {"role": "master"}, {"role": "master", "master_replid": "0" * 40}])
def test_untrusted_writer_not_ready(monkeypatch, info):
    monkeypatch.setenv("REQUIRE_MANAGED_STATE", "1")
    monkeypatch.setenv("TRANSFER_GUARD", "1")
    redis = AsyncMock()
    redis.info.return_value = info
    redis.get.return_value = b"a" * 32
    monkeypatch.setattr(state_machine, "shared_redis", redis)
    assert asyncio.run(main.readyz()).status_code == 503
    redis.connection_pool.disconnect.assert_awaited_once_with(inuse_connections=False)
    with pytest.raises(transfer_guard.Paused):
        asyncio.run(transfer_guard.generation(redis))
    with pytest.raises(RedisError):
        asyncio.run(transfer_guard.operate(redis, "enable"))
    redis.set.assert_not_awaited()


def test_infrastructure_policy():
    resources = yaml.safe_load(Path("infra/managed-state.yaml").read_text())["Resources"]
    redis = resources["State"]["Properties"]
    assert redis["AutomaticFailoverEnabled"] and redis["MultiAZEnabled"] and redis["NumCacheClusters"] >= 2
    assert redis["AtRestEncryptionEnabled"] and redis["TransitEncryptionMode"] == "required"
    assert redis["SnapshotRetentionLimit"] == 0 and "secretsmanager" in redis["AuthToken"]["Fn::Sub"]
    assert resources["CacheParameters"]["Properties"]["Properties"]["maxmemory-policy"] == "noeviction"
    db = resources["Evidence"]["Properties"]
    assert db["StorageEncrypted"] and db["MultiAZ"] and not db["PubliclyAccessible"]
    assert db["ManageMasterUserPassword"] and db["DeletionProtection"] and db["BackupRetentionPeriod"] == 14
    assert resources["VaultParameters"]["Properties"]["Parameters"]["rds.force_ssl"] == "1"


def sdk(name):
    return boto3.client(name, region_name="us-east-1", aws_access_key_id="fixture", aws_secret_access_key="fixture")


@pytest.mark.parametrize("case", ["valid", "late", "early", "public", "ingress", "same", "naive"])
def test_quarantine(case):
    rds, ec2 = sdk("rds"), sdk("ec2")
    when = datetime(2026, 1, 2, tzinfo=timezone.utc)
    db = dict(
        Engine="postgres",
        StorageEncrypted=True,
        PubliclyAccessible=case == "public",
        BackupRetentionPeriod=14,
        DBInstanceStatus="available",
        DBInstanceClass="db.t4g.medium",
        DBSubnetGroup=dict(VpcId="vpc-test", DBSubnetGroupName="private"),
        DbiResourceId="db-resource",
        DBParameterGroups=[dict(DBParameterGroupName="tls")],
        VpcSecurityGroups=[dict(VpcSecurityGroupId="sg-prod")],
    )
    target = "shield-recovery-drill"
    with Stubber(rds) as rs, Stubber(ec2) as es:
        if case not in {"same", "naive"}:
            rs.add_response("describe_db_instances", {"DBInstances": [db]}, {"DBInstanceIdentifier": "source"})
        if case not in {"same", "naive", "public"}:
            es.add_response(
                "describe_security_groups",
                {
                    "SecurityGroups": [
                        dict(
                            VpcId="vpc-test",
                            IpPermissions=[{"IpProtocol": "tcp"}] if case == "ingress" else [],
                            IpPermissionsEgress=[],
                        )
                    ]
                },
                {"GroupIds": ["sg-recovery"]},
            )
        if case in {"valid", "late", "early"}:
            rs.add_response(
                "describe_db_instance_automated_backups",
                {
                    "DBInstanceAutomatedBackups": [
                        dict(
                            Status="active",
                            RestoreWindow=dict(
                                EarliestTime=when - timedelta(hours=1), LatestTime=when + timedelta(hours=1)
                            ),
                        )
                    ]
                },
                {"DbiResourceId": "db-resource"},
            )
        if case == "valid":
            rs.add_response(
                "restore_db_instance_to_point_in_time",
                {"DBInstance": {"DBInstanceStatus": "creating"}},
                dict(
                    SourceDbiResourceId="db-resource",
                    TargetDBInstanceIdentifier=target,
                    RestoreTime=when,
                    DBInstanceClass="db.t4g.medium",
                    DBSubnetGroupName="private",
                    DBParameterGroupName="tls",
                    VpcSecurityGroupIds=["sg-recovery"],
                    PubliclyAccessible=False,
                    MultiAZ=True,
                    DeletionProtection=True,
                    BackupRetentionPeriod=14,
                    CopyTagsToSnapshot=True,
                    ManageMasterUserPassword=True,
                    Tags=[{"Key": "Purpose", "Value": "ScamShieldRecovery"}],
                ),
            )
            assert restore(rds, ec2, "source", target, when, "sg-recovery") == "creating"
        else:
            at = when + timedelta(days={"early": -1, "late": 1}.get(case, 0))
            with pytest.raises(ValueError):
                restore(
                    rds,
                    ec2,
                    target if case == "same" else "source",
                    target,
                    at.replace(tzinfo=None) if case == "naive" else at,
                    "sg-recovery",
                )
        rs.assert_no_pending_responses()
        es.assert_no_pending_responses()
