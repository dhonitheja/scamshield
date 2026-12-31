"""Cross-worker, opt-in two-way media relay. No recordings or transcript storage."""

import asyncio
import logging
import os
import uuid
from contextlib import suppress
from xml.etree import ElementTree as ET

from fastapi import Response, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from . import twilio_webhooks as hooks
from .config import public_origin
from .security import valid_ws_signature
from .state_machine import CallStateMachine

log = logging.getLogger(__name__)


PATH = "/ws/senior-media"


def enabled():
    return hooks.whisper_bridge_on() and os.getenv("SENIOR_MEDIA_BRIDGE") == "1"


def url():
    return "wss://" + public_origin().removeprefix("https://") + PATH


async def dial(machine, room, conference, source, number, *, limit, timeout, on_leg=None):
    from .whisper_bridge import caller_for, coach_destination

    dest = coach_destination(room)
    caller = await caller_for(machine, room)
    if not enabled() or not dest or not dest["to"].startswith("app:") or not caller:
        raise RuntimeError("approved app conference required")
    client = hooks.client()
    ids = []
    try:
        for role in ("phone", "conference"):
            ticket = uuid.uuid4().hex
            await machine.redis.set("guardian:link:" + ticket, f"{room}:{role}", ex=timeout + 30)
            await machine.check_dial(caller)
            if role == "phone":
                phone = await hooks.twilio_call(
                    client.calls.create,
                    from_=source,
                    to=number,
                    method="POST",
                    url=f"{public_origin()}/twilio/whisper?mediaLink={ticket}",
                    timeout=timeout,
                    time_limit=limit,
                    status_callback=f"{public_origin()}/twilio/senior-leg?room={room}",
                    status_callback_event=["completed"],
                )
                sid = phone.sid
            else:
                leg = await hooks.twilio_call(
                    client.conferences(conference).participants.create,
                    from_=source,
                    to=dest["to"].split("?")[0] + "?mediaLink=" + ticket,
                    label="senior",
                    beep="true",
                    end_conference_on_exit=True,
                    start_conference_on_enter=True,
                    time_limit=limit,
                    timeout=timeout,
                )
                sid = leg.call_sid
            ids.append(sid)
            if on_leg:
                on_leg(sid)
        return ids
    except Exception:
        for sid in ids:
            with suppress(hooks.TwilioCallError):
                await hooks.twilio_call(client.calls(sid).update, status="completed")
        raise


async def response(ticket, call_sid):
    from .whisper_bridge import ROOM_RE, SID_RE, caller_for

    root = ET.Element("Response")
    if enabled() and ROOM_RE.fullmatch(ticket) and SID_RE.fullmatch(call_sid):
        machine = CallStateMachine.from_env()
        try:
            raw = await machine.redis.getdel("guardian:link:" + ticket)
            if raw:
                room, role = (raw.decode() if isinstance(raw, bytes) else raw).split(":")
                if await caller_for(machine, room):
                    token = uuid.uuid4().hex
                    await machine.redis.set("guardian:stream:" + token, f"{room}:{role}:{call_sid}", ex=30)
                    stream = ET.SubElement(ET.SubElement(root, "Connect"), "Stream", url=url())
                    ET.SubElement(stream, "Parameter", name="ticket", value=token)
                    log.info("event=media_requested role=%s", role)
        finally:
            await machine.aclose()
    ET.SubElement(root, "Hangup")
    return Response(ET.tostring(root), media_type="application/xml")


LEASE_SECONDS = 6
PAIR_SECONDS = 45
IO_SECONDS = 2


def lease_key(room, role):
    return f"guardian:media:{{{room}}}:{role}"


def channel(nonce):
    # Redis Pub/Sub spans logical databases. Each receiver has a fresh, random channel.
    return b"guardian:audio:" + nonce


async def maintain(redis, key, owner, *, release=False):
    """Never renew or delete a replacement worker's lease."""
    async with redis.pipeline(transaction=True) as pipe:
        await pipe.watch(key)
        if await pipe.get(key) != owner:
            return False
        pipe.multi()
        if release:
            pipe.delete(key)
        else:
            pipe.expire(key, LEASE_SECONDS)
        return bool((await pipe.execute())[0])


async def forward(ws, stream, machine, room, role, caller, owner, sub):
    redis = machine.redis
    other = "phone" if role == "conference" else "conference"
    peer_key = lease_key(room, other)
    peer = None
    ready = asyncio.Event()

    async def monitor():
        nonlocal peer
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PAIR_SECONDS
        refresh = 0.0
        while True:
            async with asyncio.timeout(IO_SECONDS):
                current = await redis.get(peer_key)
                if peer is not None and current != peer:
                    return
                if current:
                    peer = current
                    ready.set()
                elif loop.time() >= deadline:
                    return
                if loop.time() >= refresh:
                    if not await maintain(redis, lease_key(room, role), owner):
                        return
                    mapped = await redis.get(hooks.ROOM_PREFIX + room)
                    if mapped != caller.encode():
                        return
                    refresh = loop.time() + 1
            await asyncio.sleep(1 if peer else 0.05)

    async def inbound():
        joining = True
        while True:
            msg = await asyncio.wait_for(ws.receive_json(), 12)
            if msg.get("event") == "stop":
                return False
            if msg.get("streamSid") != stream:
                continue
            if role == "phone" and msg.get("event") == "dtmf" and msg["dtmf"].get("digit") == "9":
                return True
            if msg.get("event") != "media":
                continue
            if joining and not ready.is_set():
                # Allow one discovery tick for simultaneous joins. Waiting on
                # every packet would build an audio backlog while ringing.
                joining = False
                with suppress(TimeoutError):
                    await asyncio.wait_for(ready.wait(), 0.1)
            if peer is None:
                continue
            payload = msg["media"]["payload"]
            if not isinstance(payload, str) or len(payload) > 16384:
                return False
            await asyncio.wait_for(redis.publish(channel(peer), b"A" + payload.encode("ascii")), IO_SECONDS)

    async def outbound():
        async for event in sub.listen():
            # Re-subscription means the connection was lost. Fail closed.
            if event["type"] != "message":
                return
            data = event["data"]
            if not data.startswith(b"A"):
                return
            await asyncio.wait_for(
                ws.send_json({"event": "media", "streamSid": stream, "media": {"payload": data[1:].decode("ascii")}}),
                0.5,  # Disconnect a stalled receiver rather than play delayed speech.
            )

    reader = asyncio.create_task(inbound())
    tasks = {reader, asyncio.create_task(outbound()), asyncio.create_task(monitor())}
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if reader in done and reader.result():
            return True
        for task in done:
            task.result()
        return False
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def disconnect(ws):
    with suppress(RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
        await asyncio.wait_for(ws.close(), 1)


async def relay(ws: WebSocket):
    from .whisper_bridge import ROOM_RE, caller_for

    if not enabled() or not valid_ws_signature(ws, url()):
        await ws.close(code=1008)
        return
    await ws.accept()
    machine = CallStateMachine.from_env()
    redis = machine.redis
    owner = uuid.uuid4().hex.encode()
    claimed = False
    notify = None
    try:
        first = await asyncio.wait_for(ws.receive_json(), 10)
        if first.get("event") == "connected":
            first = await asyncio.wait_for(ws.receive_json(), 10)
        start = first["start"]
        token = start["customParameters"]["ticket"]
        if first.get("event") != "start" or not ROOM_RE.fullmatch(token):
            return
        async with asyncio.timeout(IO_SECONDS):
            raw = await redis.getdel("guardian:stream:" + token)
            if not raw:
                return
            room, role, sid = raw.decode().split(":")
            if role not in ("phone", "conference") or start["callSid"] != sid:
                return
            caller = await caller_for(machine, room)
            if not caller:
                return
        stream = start["streamSid"]
        key = lease_key(room, role)
        async with redis.pubsub() as sub:
            async with asyncio.timeout(IO_SECONDS):
                await sub.subscribe(channel(owner))
                ack = await sub.get_message(timeout=None)
                if not ack or ack["type"] != "subscribe":
                    return
                # Advertise the receiver only after its subscription is ready.
                claimed = await redis.set(key, owner, nx=True, ex=LEASE_SECONDS)
                if not claimed:
                    return
            log.info("event=media_connected role=%s", role)
            if await forward(ws, stream, machine, room, role, caller, owner, sub):
                # Audio forwarding has stopped. Commit the handoff before closing
                # the phone stream can trigger the conference exit callback.
                async with asyncio.timeout(IO_SECONDS):
                    log.info("event=senior_keypad_received")
                    if await hooks.contain_bridged(
                        machine,
                        caller,
                        by="senior",
                        media_exit=(hooks.ROOM_PREFIX + room, key, owner),
                        close_phone=lambda: disconnect(ws),
                    ):
                        notify = caller
    except (
        WebSocketDisconnect,
        TimeoutError,
        RuntimeError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        RedisError,
    ):
        log.info("event=media_disconnected")
    finally:
        if claimed:
            with suppress(RedisError, TimeoutError):
                async with asyncio.timeout(IO_SECONDS):
                    if await maintain(redis, key, owner, release=True):
                        other = "conference" if role == "phone" else "phone"
                        peer = await redis.get(lease_key(room, other))
                        if peer:
                            await redis.publish(channel(peer), b"stop")
        await disconnect(ws)
        try:
            if notify:
                await hooks.notify_senior_exit(machine, notify, "the senior pressed 9. Check on them directly.")
        finally:
            await machine.aclose()
