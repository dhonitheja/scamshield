"""Offline checks for privacy, request bounds and transport policy."""

import asyncio
import secrets
from unittest.mock import patch

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import cognito, rate_limit
from backend.app.main import app
from backend.vault import capture, store


def test_dashboard_validation_does_not_echo_credentials(monkeypatch):
    auth = secrets.token_hex(32)
    monkeypatch.setenv("DASHBOARD_TOKEN", auth)
    marker = secrets.token_hex(80)
    with TestClient(app, headers={"Authorization": "Bearer " + auth}) as client:
        response = client.post("/api/calls/fixture/hangup", json={"token": marker})
        assert response.status_code == 422 and marker not in response.text
        assert response.headers["cache-control"] == "no-store"
        assert client.post("/api/session/login", content=b"x" * 16385).status_code == 413
        assert client.post("/twilio/voice", content=b"x" * 65537).status_code == 413
        assert client.get("/api/operations", headers=[("Authorization", "Bearer " + auth)] * 2).status_code == 400


def test_chunked_body_limit():
    async def run():
        frames = iter(
            [
                {"type": "http.request", "body": b"a" * 8192, "more_body": True},
                {"type": "http.request", "body": b"b" * 8193},
            ]
        )
        replies = []

        async def receive():
            return next(frames)

        async def send(msg):
            replies.append(msg)

        await rate_limit.RateLimit(None)(
            {"type": "http", "method": "PUT", "headers": [], "path": "/api/safeword"}, receive, send
        )
        assert replies[0]["status"] == 413

    asyncio.run(run())


def test_account_limit_shared_across_workers(monkeypatch):
    monkeypatch.setenv("COGNITO_POOL_ID", "fixture")
    monkeypatch.setenv("COGNITO_SESSION_KEY", secrets.token_urlsafe(32))

    async def run():
        async with FakeRedis() as redis:
            for _ in range(10):
                await cognito.login_limit(redis, "PrivateFixture")
            rate_limit.reset()
            with pytest.raises(HTTPException) as error:
                await cognito.login_limit(redis, "privatefixture")
            assert error.value.status_code == 429
            keys = await redis.keys("identity:attempts:*")
            assert len(keys) == 1 and b"privatefixture" not in keys[0]
            assert 0 < await redis.ttl(keys[0]) <= 60
            await cognito.login_limit(redis, "other")

    asyncio.run(run())


@pytest.mark.parametrize(
    "url", ["redis://queue/0", "rediss://queue/0", "rediss://user:fixture@queue/0?ssl_cert_reqs=none"]
)
def test_vault_queue_transport(monkeypatch, url):
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    with pytest.raises(RuntimeError, match="authenticated TLS"):
        capture.validate_queue(url)
    capture.validate_queue("rediss://user:fixture@queue/0")


@pytest.mark.parametrize(
    "config",
    [
        "host=db",
        "host=/tmp sslmode=verify-full sslrootcert=system",
        "host=db sslmode=require sslrootcert=system",
        "host=db sslmode=verify-full",
    ],
)
def test_vault_database_transport(monkeypatch, config):
    monkeypatch.setenv("SCAMSHIELD_ENV", "production")
    monkeypatch.setenv("VAULT_DATABASE_URL", config)
    with patch.object(store.psycopg, "connect") as connection:
        with pytest.raises(RuntimeError):
            store.connect()
        connection.assert_not_called()
        monkeypatch.setenv("VAULT_DATABASE_URL", "host=db sslmode=verify-full sslrootcert=/trust-db/ca.pem")
        store.connect()
        assert connection.call_args.kwargs["sslmode"] == "verify-full"
