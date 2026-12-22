"""Offline Guardian Whisper integration check. Runs only in compose.media-test.yaml."""

import asyncio
import base64
import json
import os
import sys
import uuid
from xml.etree import ElementTree as ET

import httpx
from twilio.request_validator import RequestValidator
from websockets.asyncio.client import connect

from backend.app import senior_media, twilio_webhooks
from backend.app.state_machine import CallState, CallStateMachine
from backend.app.ws_relay import CONTAIN

A, B = 8811, 8812
SIGN = RequestValidator("local-media-fixture")


def uid():
    return uuid.uuid4().hex


async def worker(port, *, load=False):
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        *(["media_load:offline_app", "--factory"] if load else ["backend.app.main:app"]),
        "--port",
        str(port),
        "--workers",
        "1",
        "--no-access-log",
        "--log-level",
        "warning",
    )


async def ready(client, port):
    async with asyncio.timeout(15):
        while True:
            try:
                if (await client.get(f"http://127.0.0.1:{port}/readyz")).status_code == 200:
                    return
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.1)


async def post(client, port, path, fields):
    signature = SIGN.compute_signature("https://offline.invalid" + path, fields)
    r = await client.post(f"http://127.0.0.1:{port}" + path, data=fields, headers={"X-Twilio-Signature": signature})
    r.raise_for_status()
    return ET.fromstring(r.content)


async def socket(port, path=senior_media.PATH):
    sig = SIGN.compute_signature("wss://offline.invalid" + path, {})
    return await connect(
        f"ws://127.0.0.1:{port}" + path, additional_headers={"X-Twilio-Signature": sig}, proxy=None, compression=None
    )


async def approve(machine):
    room, caller = uid(), "CA" + uid()
    await machine.start(caller)
    await machine.apply_risk(caller, await machine.begin_turn(caller), 0)
    assert await machine.approve_transfer(caller, await machine.issue_approval(caller), authenticated=True)
    await machine.redis.set(twilio_webhooks.ROOM_PREFIX + room, caller, ex=90)
    return room, caller


async def attach(client, machine, room, role, port, *, webhook_port=None):
    ticket, sid = uid(), "CA" + uid()
    await machine.redis.set("guardian:link:" + ticket, f"{room}:{role}", ex=30)
    # Webhook and stream deliberately go to different processes.
    xml = await post(
        client, webhook_port or (B if port == A else A), "/twilio/whisper", {"CallSid": sid, "mediaLink": ticket}
    )
    token = xml.find(".//Parameter").attrib["value"]
    ws = await socket(port)
    await ws.send(json.dumps({"event": "connected"}))
    await ws.send(
        json.dumps(
            {
                "event": "start",
                "start": {"callSid": sid, "streamSid": "MZ" + role, "customParameters": {"ticket": token}},
            }
        )
    )
    return ws


async def frame(ws, role, data):
    await ws.send(json.dumps({"event": "media", "streamSid": "MZ" + role, "media": {"payload": data}}))


async def exchange(src, dst, role, payload):
    other = "conference" if role == "phone" else "phone"
    await frame(src, role, payload)
    msg = json.loads(await asyncio.wait_for(dst.recv(), 2))
    assert msg == {"event": "media", "streamSid": "MZ" + other, "media": {"payload": payload}}


async def digit(ws, role):
    await ws.send(json.dumps({"event": "dtmf", "streamSid": "MZ" + role, "dtmf": {"digit": "9"}}))


async def check(client, machine, processes):
    room, caller = await approve(machine)
    room2, other = await approve(machine)
    phone = await attach(client, machine, room, "phone", A)
    peer = await attach(client, machine, room, "conference", B)
    second = await attach(client, machine, room2, "phone", B)
    second_peer = await attach(client, machine, room2, "conference", A)
    async with asyncio.timeout(4):
        while len(await machine.redis.keys("guardian:media:*")) != 4:
            await asyncio.sleep(0.02)
    duplicate = await attach(client, machine, room, "phone", B)
    await asyncio.wait_for(duplicate.wait_closed(), 3)
    await digit(peer, "conference")
    for i in range(100):
        frames = [base64.b64encode(bytes([v, i]) * 80).decode() for v in range(4)]
        await asyncio.gather(
            exchange(phone, peer, "phone", frames[0]),
            exchange(peer, phone, "conference", frames[1]),
            exchange(second, second_peer, "phone", frames[2]),
            exchange(second_peer, second, "conference", frames[3]),
        )
        await asyncio.sleep(0.02)
    assert (await machine.snapshot(caller)).state == CallState.APPROVED_TRANSFER
    print("PASS two simultaneous rooms, 400 synthetic frames, duplicate rejection and conference digit ignored")
    await digit(phone, "phone")
    await asyncio.wait_for(asyncio.gather(phone.wait_closed(), peer.wait_closed()), 4)
    assert (await machine.snapshot(caller)).state == CallState.CONTAINMENT
    path = "/twilio/conference-exit?room=" + room
    assert (await post(client, B, path, {"CallSid": caller})).find(".//ConversationRelay") is not None
    assert (await post(client, A, path, {"CallSid": caller})).find("Hangup") is not None
    relay = await socket(A, "/ws/relay")
    await relay.send(json.dumps({"type": "setup", "callSid": caller, "customParameters": {"handoff": "containment"}}))
    assert json.loads(await asyncio.wait_for(relay.recv(), 3))["token"] == CONTAIN
    await relay.close()
    await exchange(second, second_peer, "phone", "AQ==")
    assert (await machine.snapshot(other)).state == CallState.APPROVED_TRANSFER
    print("PASS senior 9, both sockets closed, one-time callback and containment response, other room unaffected")
    processes[0].kill()
    await processes[0].wait()
    await asyncio.wait_for(second.wait_closed(), senior_media.LEASE_SECONDS + 3)
    async with asyncio.timeout(3):
        while await machine.redis.keys("guardian:media:*"):
            await asyncio.sleep(0.05)
    print("PASS killed worker, peer closed and media leases cleared")


async def main():
    if (
        os.getenv("REDIS_URL") != "redis://media-redis:6379/0"
        or os.getenv("PUBLIC_BASE_URL") != "https://offline.invalid"
    ):
        raise RuntimeError("Use the isolated media test compose file")
    machine = CallStateMachine.from_env()
    processes = []
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            for port in (A, B):
                processes.append(await worker(port))
            await asyncio.gather(ready(client, A), ready(client, B))
            await asyncio.wait_for(check(client, machine, processes), 45)
    finally:
        for process in processes:
            if process.returncode is None:
                process.terminate()
                await process.wait()
        await machine.aclose()


if __name__ == "__main__":
    asyncio.run(main())
