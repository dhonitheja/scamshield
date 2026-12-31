"""Exercise real FastAPI routes with isolated Redis and AWS SDK responses only."""

import secrets

import boto3
import pytest
from botocore.stub import Stubber
from cryptography.fernet import Fernet
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient

from backend.app import cognito, state_machine
from backend.app.main import app

ORIGIN = "https://dashboard.example.org"
CLIENT = "offlineclient123"
POOL = "us-east-1_Offline"
LOGIN = {"username": "fixture", "password": secrets.token_urlsafe(18)}
CODE = {"code": "123456"}
CHALLENGE = "synthetic-session-value"
TOKEN = secrets.token_urlsafe(60)
GROUP = "offline-caregivers"


@pytest.fixture
def gateway(monkeypatch):
    for name, value in dict(
        COGNITO_ENABLED="1",
        REQUIRE_DASHBOARD_MFA="1",
        COGNITO_POOL_ID=POOL,
        COGNITO_CLIENT_ID=CLIENT,
        HOUSEHOLD_ID="offline",
        DASHBOARD_ORIGIN=ORIGIN,
        COGNITO_SESSION_KEY=Fernet.generate_key().decode(),
        TRANSFER_GUARD="1",
    ).items():
        monkeypatch.setenv(name, value)
    sdk = boto3.client(
        "cognito-idp", region_name="us-east-1", aws_access_key_id="fixture", aws_secret_access_key="fixture"
    )
    monkeypatch.setattr(cognito, "provider", lambda: sdk)
    redis = FakeRedis()
    monkeypatch.setattr(state_machine, "connect", lambda: redis)
    with (
        Stubber(sdk) as stub,
        TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN, "X-ScamShield-Request": "dashboard"}) as client,
    ):
        yield client, stub
        stub.assert_no_pending_responses()


def membership(stub, group=GROUP):
    stub.add_response("get_user", {"Username": "fixture", "UserAttributes": []}, {"AccessToken": TOKEN})
    stub.add_response(
        "admin_list_groups_for_user", {"Groups": [{"GroupName": group}]}, {"UserPoolId": POOL, "Username": "fixture"}
    )


def configured(stub, pool=POOL):
    stub.add_response(
        "describe_user_pool_client",
        {"UserPoolClient": {"UserPoolId": pool, "ClientId": CLIENT, "EnableTokenRevocation": True}},
        {"UserPoolId": POOL, "ClientId": CLIENT},
    )


def start_challenge(client, stub):
    configured(stub)
    stub.add_response(
        "initiate_auth",
        {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": CHALLENGE},
        {
            "ClientId": CLIENT,
            "AuthFlow": "USER_PASSWORD_AUTH",
            "AuthParameters": {"USERNAME": "fixture", "PASSWORD": LOGIN["password"]},
        },
    )
    r = client.post("/api/session/login", json=LOGIN)
    assert r.json() == {"step": "mfa"}
    return client.cookies[cognito.CHALLENGE]


def login(client, stub):
    challenge = start_challenge(client, stub)
    assert client.get("/api/operations").status_code == 401
    return challenge


def test_replaced_challenge_is_consumed(gateway):
    client, stub = gateway
    old = login(client, stub)
    assert login(client, stub) != old
    response = client.post("/api/session/mfa", headers={"Cookie": cognito.CHALLENGE + "=" + old}, json=CODE)
    assert response.status_code == 401


def authenticate(client, stub):
    challenge = login(client, stub)
    stub.add_response(
        "respond_to_auth_challenge",
        {"AuthenticationResult": {"AccessToken": TOKEN, "ExpiresIn": 3600}},
        {
            "ClientId": CLIENT,
            "Session": CHALLENGE,
            "ChallengeName": "SOFTWARE_TOKEN_MFA",
            "ChallengeResponses": {"USERNAME": "fixture", "SOFTWARE_TOKEN_MFA_CODE": CODE["code"]},
        },
    )
    membership(stub)
    r = client.post("/api/session/mfa", json=CODE)
    assert r.json() == {"step": "authenticated"}
    assert TOKEN not in str(r.headers) and TOKEN not in r.text
    assert all(flag in r.headers["set-cookie"] for flag in ("Secure", "HttpOnly", "SameSite=strict"))
    assert (
        client.post("/api/session/mfa", headers={"Cookie": cognito.CHALLENGE + "=" + challenge}, json=CODE).status_code
        == 401
    )
    return client.cookies[cognito.COOKIE]


def test_login_operations_logout_and_replay(gateway, monkeypatch):
    client, stub = gateway
    value = authenticate(client, stub)
    for headers in (
        {"Authorization": "Bearer fixture"},
        {"X-ScamShield-Identity": "forged"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert client.get("/api/operations", headers=headers).status_code == 401
    membership(stub)
    assert client.get("/api/operations").json()["control"] == "paused"
    monkeypatch.setattr(cognito, "STREAM_SECONDS", 0.08)
    membership(stub)
    assert client.get("/api/events").status_code == 200
    assert client.post("/api/session/logout", headers={"Origin": "https://other.example.org"}).status_code == 401
    stub.add_response("global_sign_out", {}, {"AccessToken": TOKEN})
    assert client.post("/api/session/logout").status_code == 200
    assert client.get("/api/events", headers={"Cookie": cognito.COOKIE + "=" + value}).status_code == 401


@pytest.mark.parametrize("reason", ["membership", "revoked", "offline", "logout"])
def test_fail_closed(gateway, reason):
    client, stub = gateway
    authenticate(client, stub)
    if reason == "membership":
        membership(stub, "another-caregivers")
    else:
        stub.add_client_error(
            "global_sign_out" if reason == "logout" else "get_user",
            "NotAuthorizedException" if reason == "revoked" else "InternalErrorException",
        )
    if reason == "logout":
        assert client.post("/api/session/logout").status_code == 503
    else:
        assert client.get("/api/operations").status_code == (503 if reason == "offline" else 401)
    if reason != "offline":
        assert client.get("/api/operations").status_code == 401


@pytest.mark.parametrize("failure", ["redis", "provider", "expired"])
def test_logout_clears_browser_even_when_revocation_unconfirmed(gateway, monkeypatch, failure):
    client, stub = gateway
    value = authenticate(client, stub)
    pending = start_challenge(client, stub)
    if failure == "redis":
        monkeypatch.setattr(state_machine, "shared_redis", None)
    elif failure == "provider":
        stub.add_client_error("global_sign_out", "InternalErrorException")
    else:
        client.cookies.delete(cognito.COOKIE)
    response = client.post("/api/session/logout")
    assert response.status_code == (401 if failure == "expired" else 503)
    assert response.headers["cache-control"] == "no-store"
    assert cognito.COOKIE not in client.cookies and cognito.CHALLENGE not in client.cookies
    assert len(response.headers.get_list("set-cookie")) == 2
    if failure != "redis":
        assert (
            client.post(
                "/api/session/mfa", headers={"Cookie": cognito.CHALLENGE + "=" + pending}, json=CODE
            ).status_code
            == 401
        )
    if failure == "provider":
        assert client.get("/api/operations", headers={"Cookie": cognito.COOKIE + "=" + value}).status_code == 401


def test_membership_cursor_loop_denies_access_without_revoking_session(gateway):
    client, stub = gateway
    authenticate(client, stub)
    stub.add_response("get_user", {"Username": "fixture", "UserAttributes": []})
    for _ in range(2):
        stub.add_response("admin_list_groups_for_user", {"Groups": [], "NextToken": "repeated"})
    assert client.get("/api/operations").status_code == 503
    membership(stub)
    assert client.get("/api/operations").status_code == 200


def test_duplicate_credentials_are_rejected_before_provider(gateway):
    client, _ = gateway
    result = client.post(
        "/api/session/login",
        headers={"Content-Type": "application/json"},
        content=b'{"username":"first","username":"second","password":"fixture"}',
    )
    assert result.status_code == 401
    assert "fixture" not in result.text


def test_no_password_only_or_bad_otp(gateway):
    client, stub = gateway
    configured(stub, "us-east-1_Other")
    assert client.post("/api/session/login", json=LOGIN).status_code == 503
    configured(stub)
    stub.add_response("initiate_auth", {"AuthenticationResult": {"AccessToken": TOKEN}})
    assert client.post("/api/session/login", json=LOGIN).status_code == 401
    login(client, stub)
    stub.add_client_error("respond_to_auth_challenge", "CodeMismatchException")
    assert client.post("/api/session/mfa", json=CODE).status_code == 401
    assert client.post("/api/session/mfa", json=CODE).status_code == 401
    assert client.get("/api/operations").status_code == 401
