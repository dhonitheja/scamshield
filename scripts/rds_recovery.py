"""Restore only to a new quarantined instance. No automatic cutover or deletion."""

import argparse
from datetime import datetime, timezone


def restore(rds, ec2, source, target, at, quarantine):
    if not target.startswith("shield-recovery-") or source.lower() == target.lower():
        raise ValueError("Choose a new shield-recovery- identifier")
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("Specify an explicit time zone")
    db = rds.describe_db_instances(DBInstanceIdentifier=source)["DBInstances"][0]
    if (
        db["Engine"] != "postgres"
        or not db["StorageEncrypted"]
        or db["PubliclyAccessible"]
        or not db["BackupRetentionPeriod"]
        or db["DBInstanceStatus"] != "available"
    ):
        raise ValueError("Expected a private encrypted PostgreSQL source with backups")
    group = ec2.describe_security_groups(GroupIds=[quarantine])["SecurityGroups"][0]
    if (
        group["VpcId"] != db["DBSubnetGroup"]["VpcId"]
        or group["IpPermissions"]
        or group["IpPermissionsEgress"]
        or any(g["VpcSecurityGroupId"] == quarantine for g in db["VpcSecurityGroups"])
    ):
        raise ValueError("Use a separate deny-all quarantine security group in the source VPC")
    backups = rds.describe_db_instance_automated_backups(DbiResourceId=db["DbiResourceId"])
    active = [b for b in backups["DBInstanceAutomatedBackups"] if b["Status"] == "active"]
    if len(active) != 1:
        raise ValueError("No unique active backup window")
    window = active[0]["RestoreWindow"]
    instant = at.astimezone(timezone.utc)
    if not window["EarliestTime"] <= instant <= window["LatestTime"]:
        raise ValueError("Target outside the available restore window")
    return rds.restore_db_instance_to_point_in_time(
        SourceDbiResourceId=db["DbiResourceId"],
        TargetDBInstanceIdentifier=target,
        RestoreTime=instant,
        DBInstanceClass=db["DBInstanceClass"],
        DBSubnetGroupName=db["DBSubnetGroup"]["DBSubnetGroupName"],
        DBParameterGroupName=db["DBParameterGroups"][0]["DBParameterGroupName"],
        VpcSecurityGroupIds=[quarantine],
        PubliclyAccessible=False,
        MultiAZ=True,
        DeletionProtection=True,
        BackupRetentionPeriod=db["BackupRetentionPeriod"],
        CopyTagsToSnapshot=True,
        ManageMasterUserPassword=True,
        Tags=[{"Key": "Purpose", "Value": "ScamShieldRecovery"}],
    )["DBInstance"]["DBInstanceStatus"]


if __name__ == "__main__":
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("profile", "region", "source", "target", "quarantine"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--create-billable-restore", action="store_true", required=True)
    args = parser.parse_args()
    try:
        aws = boto3.Session(profile_name=args.profile, region_name=args.region)
        print(restore(aws.client("rds"), aws.client("ec2"), args.source, args.target, args.at, args.quarantine))
    except (BotoCoreError, ClientError, KeyError, IndexError, ValueError) as exc:
        raise SystemExit("Restore request failed: " + type(exc).__name__ + ". Check RDS before retrying.") from None
