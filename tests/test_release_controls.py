import asyncio
import time
from unittest.mock import AsyncMock
import jwt
import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from backend.app import dashboard_api, transfer_guard as guard, whisper_bridge as bridge
from backend.app.main import app
from backend.app.state_machine import CallStateMachine


@pytest.fixture
def machine(monkeypatch):
    monkeypatch.setenv("TRANSFER_GUARD", "1")
    monkeypatch.setenv("MAX_ACTIVE_TRANSFERS", "1")
    monkeypatch.setenv("TRANSFER_BUDGET_CENTS", "100")
    monkeypatch.setenv("TRANSFER_RESERVE_CENTS", "50")
    return CallStateMachine(FakeRedis())


def test_capacity_and_daily_reserve(machine):
    async def run(r):
        await guard.operate(r, "enable")
        permit = await guard.generation(r)
        await guard.admit(r, permit, reserve=True, sid="first")
        with pytest.raises(guard.Paused):
            await guard.admit(r, permit, reserve=True, sid="second")
        assert (await guard.overview(r))["reserved"] == 50
        await guard.release(r, "first")
        await guard.admit(r, permit, reserve=True, sid="second")
        await guard.release(r, "second")
        with pytest.raises(guard.Paused):
            await guard.admit(r, permit, reserve=True, sid="third")
        assert 0 < await r.ttl(guard.SPEND) <= 86400
        assert (await guard.overview(r))["reserved"] == 100

    asyncio.run(run(machine.redis))


def test_coach_loss_notifies_only_for_active_room(machine, monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(bridge.hooks, "twilio_call", send)
    active = AsyncMock(return_value=None)
    monkeypatch.setattr(bridge, "caller_for", active)

    async def run():
        await bridge.coach_loss(machine, "room", "disconnect")
        send.assert_not_called()
        active.return_value = "test-call"
        await asyncio.gather(*(bridge.coach_loss(machine, "room", "disconnect") for _ in range(4)))
        send.assert_awaited_once()
        assert (await guard.overview(machine.redis))["coach_loss"]

    asyncio.run(run())


def test_household_mfa_and_private_status(machine, monkeypatch):
    key = "x" * 48
    monkeypatch.setenv("REQUIRE_DASHBOARD_MFA", "1")
    monkeypatch.setenv("HOUSEHOLD_ID", "house-a")
    monkeypatch.setenv("GATEWAY_SIGNING_SECRET", key)
    monkeypatch.setenv("DASHBOARD_TOKEN", "fixture")
    app.dependency_overrides[dashboard_api.get_machine] = lambda: machine
    headers = {"Authorization": "Bearer fixture"}
    now = int(time.time())
    base = dict(
        sub="caregiver", role="caregiver", aud="house-a", iss="scamshield-gateway", iat=now, exp=now + 120, amr=["mfa"]
    )
    try:
        with TestClient(app) as client:
            assert client.get("/api/operations", headers=headers).status_code == 401
            for changes in (
                dict(aud="house-b"),
                dict(aud=["house-a", "house-b"]),
                dict(sub="   "),
                dict(amr=["mfa", None]),
                dict(role="support"),
                dict(amr=["pwd"]),
                dict(exp=now - 1),
                dict(exp=now + 301),
            ):
                headers["x-scamshield-identity"] = jwt.encode(base | changes, key, algorithm="HS256")
                assert client.get("/api/operations", headers=headers).status_code == 401
            headers["x-scamshield-identity"] = jwt.encode(base, key, algorithm="HS256")
            response = client.get("/api/operations", headers=headers)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert response.json()["control"] == "paused"
            assert "house-a" not in response.text
    finally:
        app.dependency_overrides.pop(dashboard_api.get_machine, None)
