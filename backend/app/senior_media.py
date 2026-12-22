"""Single-worker, opt-in two-way media relay. No recordings or transcript storage."""

import asyncio
import logging
import os
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from fastapi import Response, WebSocket, WebSocketDisconnect

from . import twilio_webhooks as hooks
from .config import public_origin
from .security import valid_ws_signature
from .state_machine import CallStateMachine

log = logging.getLogger(__name__)


@dataclass
class Room:
    sockets: dict[str, tuple[WebSocket, str]] = field(default_factory=dict)
    exiting: bool = False


_pairs: dict[str, Room] = {}
PATH = "/ws/senior-media"


def enabled():
    return hooks.whisper_bridge_on() and os.getenv("SENIOR_MEDIA_BRIDGE") == "1"


def url():
    return "wss://" + public_origin().removeprefix("https://") + PATH


async def dial(machine, room, conference, source, number, *, limit, timeout, on_leg=None):
    from .whisper_bridge import caller_for, coach_destination

    dest = coach_destination(room)
    if not enabled() or not dest or not dest["to"].startswith("app:") or not await caller_for(machine, room):
        raise RuntimeError("approved app conference required")
    client = hooks.client()
    ids = []
    try:
        for role in ("phone", "conference"):
            ticket = uuid.uuid4().hex
            await machine.redis.set("guardian:link:" + ticket, f"{room}:{role}", ex=timeout + 30)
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


async def relay(ws: WebSocket):
    from .whisper_bridge import ROOM_RE, caller_for

    if not enabled() or not valid_ws_signature(ws, url()):
        await ws.close(code=1008)
        return
    await ws.accept()
    machine = CallStateMachine.from_env()
    pair = None
    try:
        first = await asyncio.wait_for(ws.receive_json(), 10)
        if first.get("event") == "connected":
            first = await asyncio.wait_for(ws.receive_json(), 10)
        start = first["start"]
        token = start["customParameters"]["ticket"]
        if first.get("event") != "start" or not ROOM_RE.fullmatch(token):
            return
        raw = await machine.redis.getdel("guardian:stream:" + token)
        if not raw:
            return
        room, role, sid = (raw.decode() if isinstance(raw, bytes) else raw).split(":")
        if start["callSid"] != sid or not await caller_for(machine, room):
            return
        stream = start["streamSid"]
        other = "phone" if role == "conference" else "conference"
        group = _pairs.setdefault(room, Room())
        if role in group.sockets or group.exiting:
            return
        pair = group.sockets
        pair[role] = (ws, stream)
        log.info("event=media_connected role=%s", role)
        deadline = asyncio.get_running_loop().time() + 45
        while True:
            msg = await asyncio.wait_for(ws.receive_json(), 12)
            if msg.get("event") == "stop":
                break
            if msg.get("streamSid") != stream:
                continue
            if role == "phone" and msg.get("event") == "dtmf" and msg["dtmf"].get("digit") == "9":
                # Stop forwarding both ways. Keep the conference alive until
                # its exit callback has been authorized, even on long calls.
                group.exiting = True
                # End Connect immediately so the next TwiML verb (Hangup) runs even
                # while the caller redirect is waiting for the provider.
                with suppress(RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
                    await asyncio.wait_for(ws.close(), 1)
                caller = await caller_for(machine, room)
                if caller:
                    log.info("event=senior_keypad_received")
                    if await hooks.contain_bridged(machine, caller, by="senior", media_room=room):
                        # Ending the conference triggers the caller's Dial.action.
                        if other in pair:
                            with suppress(RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
                                await asyncio.wait_for(pair.pop(other)[0].close(), 1)
                        await hooks.notify_senior_exit(machine, caller, "the senior pressed 9. Check on them directly.")
                break
            if group.exiting:
                continue
            if other not in pair:
                if asyncio.get_running_loop().time() > deadline:
                    break
                continue
            if msg.get("event") == "media":
                peer, target = pair[other]
                await asyncio.wait_for(
                    peer.send_json(
                        {"event": "media", "streamSid": target, "media": {"payload": msg["media"]["payload"]}}
                    ),
                    2,
                )
    except (WebSocketDisconnect, TimeoutError, RuntimeError, KeyError, ValueError, TypeError, OSError):
        log.info("event=media_disconnected")
    finally:
        if pair is not None and _pairs.get(room) is group:
            del _pairs[room]
            if other in pair:
                with suppress(RuntimeError, OSError, WebSocketDisconnect):
                    await pair[other][0].close()
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await ws.close()
        await machine.aclose()
