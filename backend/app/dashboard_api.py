"""Authenticated caregiver controls and a replayable stream of redacted call events."""

import hashlib
import time
from fastapi import Request
import re
import secrets
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictBool

from . import transfer_guard, twilio_webhooks
from redis.exceptions import RedisError
from .events import STREAM, publish_call  # re-exported: tests and older callers use dashboard_api.*
from .security import require_dashboard
from .state_machine import CallState, CallStateMachine, StateContention

router = APIRouter(prefix="/api", dependencies=[Depends(require_dashboard)])


async def get_machine():
    machine = CallStateMachine.from_env()
    try:
        yield machine
    finally:
        await machine.aclose()


async def stream_events(redis, cursor, expires=None):
    while expires is None or time.time() < expires:
        wait = 15000 if expires is None else max(1, min(15000, int((expires - time.time()) * 1000)))
        batches = await redis.xread({STREAM: cursor}, count=64, block=wait)
        if expires is not None and time.time() >= expires:
            return
        if not batches:
            yield ": heartbeat\n\n"
        for _, events in batches:
            for entry_id, fields in events:
                if expires is not None and time.time() >= expires:
                    return
                cursor = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
                data = fields.get("event") or fields[b"event"]
                if isinstance(data, bytes):
                    data = data.decode()
                yield f"id: {cursor}\nevent: call\ndata: {data}\n\n"


@router.get("/operations")
async def operations(response: Response, machine=Depends(get_machine)):
    response.headers["Cache-Control"] = "no-store"
    try:
        return await transfer_guard.overview(machine.redis)
    except (RedisError, ValueError, RuntimeError):
        raise HTTPException(503, "Status unavailable") from None


@router.get("/events")
async def events(request: Request, last_event_id: str = Header("0-0"), machine=Depends(get_machine)):
    if not re.fullmatch(r"[0-9]{1,19}-[0-9]{1,19}", last_event_id):
        raise HTTPException(400, "Invalid event cursor")
    return StreamingResponse(
        stream_events(machine.redis, last_event_id, getattr(request.state, "identity_until", None)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class TokenRequest(BaseModel):
    action: Literal["transfer", "hangup", "contain"]


class Credential(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class RoseRequest(BaseModel):
    enabled: StrictBool


@contextmanager
def call_errors():
    try:
        yield
    except StateContention:
        raise HTTPException(503, "Call state busy, retry", headers={"Retry-After": "1"}) from None
    except KeyError:
        raise HTTPException(404, "Unknown call") from None
    except ValueError:
        raise HTTPException(409, "Action unavailable or credential expired") from None
    except twilio_webhooks.TwilioCallError:
        raise HTTPException(502, "Twilio call update failed") from None


def hangup_key(sid, token, action="hangup"):
    """Single-use caregiver credential, bound to one call and one action (a hangup token cannot contain)."""
    digest = hashlib.sha256(f"{sid}\0{token}".encode()).hexdigest()
    return f"scamshield:{action}:{digest}"


@router.post("/calls/{sid}/token")
async def issue_token(sid: str, body: TokenRequest, response: Response, machine=Depends(get_machine)):
    with call_errors():
        if body.action == "transfer":
            token = await machine.issue_approval(sid)
            await publish_call(machine, sid, await machine.snapshot(sid))
        else:
            snapshot = await machine.snapshot(sid)
            if snapshot.state == CallState.MESSAGE_CLOSED:
                raise ValueError("Closed")
            token = secrets.token_urlsafe(32)
            await machine.redis.set(hangup_key(sid, token, body.action), "1", ex=machine.token_ttl)
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}


@router.post("/calls/{sid}/transfer", status_code=204)
async def transfer(sid: str, body: Credential, machine=Depends(get_machine)):
    with call_errors():
        await twilio_webhooks.transfer_call(machine, sid, body.token)
    return Response(status_code=204)


@router.post("/calls/{sid}/hangup", status_code=204)
async def hangup(sid: str, body: Credential, machine=Depends(get_machine)):
    with call_errors():
        if not await machine.redis.delete(hangup_key(sid, body.token)):
            raise ValueError("Invalid credential")
        await twilio_webhooks.hangup_call(machine, sid)
    return Response(status_code=204)


@router.post("/calls/{sid}/contain", status_code=204)
async def contain(sid: str, body: Credential, machine=Depends(get_machine)):
    """Fallback B (ADR-020): the caregiver's press-9. Valid only while the call is bridged to the senior."""
    with call_errors():
        if not await machine.redis.delete(hangup_key(sid, body.token, "contain")):
            raise ValueError("Invalid credential")
        if not await twilio_webhooks.contain_bridged(machine, sid, by="caregiver"):
            raise ValueError("Call is not bridged")
    return Response(status_code=204)


@router.post("/calls/{sid}/rose", status_code=204)
async def rose(sid: str, body: RoseRequest, machine=Depends(get_machine)):
    with call_errors():
        snapshot = await machine.set_rose(sid, enabled=body.enabled)
        await publish_call(machine, sid, snapshot)
    return Response(status_code=204)


class SafewordRequest(BaseModel):
    digits: object  # any JSON type: set_safeword rejects non-strings, so pydantic never echoes a number back


@router.put("/safeword", status_code=204)
async def safeword(body: SafewordRequest, machine=Depends(get_machine)):
    """Family keypad safe word. Validated by hand: a pydantic 422 would echo the digits back."""
    try:
        await machine.set_safeword(body.digits)
    except ValueError:
        raise HTTPException(422, "Safe word must be 6-12 digits") from None
    return Response(status_code=204)
