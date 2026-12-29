"""Test a fresh Cognito MFA challenge and the isolated local dashboard boundary. No phone or email."""

import argparse
import base64
import os
import secrets
import subprocess
import time

import boto3
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP


def dashboard():
    # Only an assertion made with the offline fixture key enters Docker. No Cognito tokens.
    code = """
import time, os, httpx, jwt
assert os.environ["TWILIO_AUTH_TOKEN"]=="fixture"
assert os.environ["HOUSEHOLD_ID"]=="offline"
now=int(time.time())
claims=dict(iss="scamshield-gateway",sub="fixture",amr=["mfa"],role="caregiver",aud="offline",iat=now,exp=now+60)
with httpx.Client(trust_env=False) as c:
    for changes,expected in [({"amr":["pwd"]},401),({"aud":"other"},401),({"role":"viewer"},401),({"iat":now-70,"exp":now-10},401),({},200)]:
        token=jwt.encode(claims|changes,os.environ["GATEWAY_SIGNING_SECRET"],algorithm="HS256")
        headers={"x-scamshield-identity":token,"Authorization":"Bearer "+os.environ["DASHBOARD_TOKEN"]}
        response=c.get("http://dashboard:3000/api/operations",headers=headers)
        assert response.status_code==expected, response.status_code
        if expected==200:
            assert response.json()["control"]=="paused"
"""
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            "scamshield-staging",
            "-f",
            "compose.yaml",
            "-f",
            "compose.production.yaml",
            "-f",
            "compose.production-test.yaml",
            "exec",
            "-T",
            "backend",
            "python",
            "-",
        ],
        input=code,
        text=True,
        check=True,
        env={**os.environ, "COMPOSE_DISABLE_ENV_FILE": "1"},
        timeout=35,
    )
    print("PASS simulated gateway: authenticated, missing MFA, wrong role, wrong household and expired session")


def drill():
    client = boto3.client("cognito-idp", region_name="us-east-1")
    name = "scamshield-mfa-" + secrets.token_hex(6)
    user = "fixture-" + secrets.token_hex(6)
    password = secrets.token_urlsafe(24) + "a3Y!"
    print("Temporary MFA pool", name, flush=True)
    pool = client.create_user_pool(
        PoolName=name,
        AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},
        AccountRecoverySetting={"RecoveryMechanisms": [{"Priority": 1, "Name": "admin_only"}]},
        UserPoolTags={"Purpose": "ScamShieldTemporaryStaging"},
    )["UserPool"]["Id"]
    try:
        client.set_user_pool_mfa_config(
            UserPoolId=pool, SoftwareTokenMfaConfiguration={"Enabled": True}, MfaConfiguration="ON"
        )
        app = client.create_user_pool_client(
            UserPoolId=pool,
            ClientName="staging",
            GenerateSecret=False,
            ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH"],
            EnableTokenRevocation=True,
            PreventUserExistenceErrors="ENABLED",
        )["UserPoolClient"]["ClientId"]
        client.admin_create_user(
            UserPoolId=pool,
            Username=user,
            TemporaryPassword=secrets.token_urlsafe(24) + "a3Y!",
            MessageAction="SUPPRESS",
        )
        client.admin_set_user_password(UserPoolId=pool, Username=user, Password=password, Permanent=True)
        client.create_group(UserPoolId=pool, GroupName="offline-caregivers")
        client.admin_add_user_to_group(UserPoolId=pool, Username=user, GroupName="offline-caregivers")

        def login():
            return client.initiate_auth(
                ClientId=app, AuthFlow="USER_PASSWORD_AUTH", AuthParameters={"USERNAME": user, "PASSWORD": password}
            )

        first = login()
        assert first.get("ChallengeName") == "MFA_SETUP" and "AuthenticationResult" not in first
        challenge = client.associate_software_token(Session=first["Session"])
        seed = challenge["SecretCode"]
        # Cognito requires HMAC-SHA1 for TOTP only. SHA-256 codes fail verification.
        # https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-mfa-totp.html
        # nosemgrep: python.cryptography.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
        otp = TOTP(base64.b32decode(seed + "=" * (-len(seed) % 8)), 6, SHA1(), 30)
        now = int(time.time())
        verify = client.verify_software_token(Session=challenge["Session"], UserCode=otp.generate(now).decode())
        assert verify["Status"] == "SUCCESS"
        auth = client.respond_to_auth_challenge(
            ClientId=app, ChallengeName="MFA_SETUP", Session=verify["Session"], ChallengeResponses={"USERNAME": user}
        )["AuthenticationResult"]
        client.global_sign_out(AccessToken=auth["AccessToken"])
        print("PASS enrollment with time-based authenticator, no delivery channels", flush=True)
        time.sleep(32 - now % 30)
        second = login()
        assert second.get("ChallengeName") == "SOFTWARE_TOKEN_MFA" and "AuthenticationResult" not in second
        auth = client.respond_to_auth_challenge(
            ClientId=app,
            ChallengeName="SOFTWARE_TOKEN_MFA",
            Session=second["Session"],
            ChallengeResponses={"USERNAME": user, "SOFTWARE_TOKEN_MFA_CODE": otp.generate(time.time()).decode()},
        )["AuthenticationResult"]
        token = auth["AccessToken"]
        assert client.get_user(AccessToken=token)["Username"] == user
        assert any(
            g["GroupName"] == "offline-caregivers"
            for g in client.admin_list_groups_for_user(UserPoolId=pool, Username=user)["Groups"]
        )
        print("PASS password alone withheld session, fresh MFA challenge and caregiver membership confirmed")
        dashboard()
        client.global_sign_out(AccessToken=token)
        try:
            client.get_user(AccessToken=token)
        except client.exceptions.NotAuthorizedException:
            print("PASS Cognito session revoked")
        else:
            raise AssertionError("Session still active")
    finally:
        client.delete_user_pool(UserPoolId=pool)
        try:
            client.describe_user_pool(UserPoolId=pool)
        except client.exceptions.ResourceNotFoundException:
            print("PASS pool deletion verified")
        else:
            raise AssertionError("Pool still present")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--temporary-aws", action="store_true", required=True)
    parser.parse_args()
    try:
        drill()
    except ClientError as exc:
        print("AWS operation failed", exc.operation_name, exc.response["Error"]["Code"])
        raise SystemExit(1) from None
