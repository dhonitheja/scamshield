"""Isolated, paced Guardian Whisper load test. Requires compose.media-test.yaml."""

import argparse
import asyncio
import base64
import json
import logging
import math
import os
import struct
import time
from collections import defaultdict

import httpx
from websockets.exceptions import ConnectionClosedOK

import media_workers_test as lab
from backend.app import whisper_bridge
from backend.app.classifier import POLICY_VERSION, Category, Classification, Signal
from backend.app.state_machine import CallState, CallStateMachine
from backend.app.whisper import APP_TEMPLATES
from backend.app.ws_relay import CONTAIN


def isolated():
    if (
        os.getenv("REDIS_URL") != "redis://media-redis:6379/0"
        or os.getenv("PUBLIC_BASE_URL") != "https://offline.invalid"
        or os.getenv("TWILIO_ACCOUNT_SID")
        or os.getenv("ANTHROPIC_API_KEY")
    ):
        raise RuntimeError("Use only the offline media test compose project")


def offline_app():
    isolated()
    from backend.app.main import app

    async def classify(turn_id, turns):
        text = turns[turn_id]
        category = Category.PAYMENT if "gift" in text else Category.CREDENTIALS
        await asyncio.sleep(0.1)
        return Classification(
            turn_id=turn_id,
            policy_version=POLICY_VERSION,
            uncertainty_note="",
            signals=[Signal(turn_id=turn_id, category=category, quote=text)],
        )

    whisper_bridge.classify_turn = classify
    logging.getLogger("backend.app").setLevel(logging.WARNING)
    return app


async def setup(client, machine, index, ports):
    a, b = ports if index % 2 == 0 else ports[::-1]
    room, caller = await lab.approve(machine)
    phone, peer = await asyncio.gather(
        lab.attach(client, machine, room, "phone", a, webhook_port=b),
        lab.attach(client, machine, room, "conference", b, webhook_port=a),
    )
    xml = await lab.post(client, b, "/twilio/whisper", {"coachRoom": room})
    assert xml.find(".//Parameter").attrib["value"] == room
    coach = await lab.socket(a, "/ws/whisper")
    await coach.send(json.dumps({"type": "setup", "customParameters": {"room": room}}))
    return (room, caller, phone, peer, coach, a, b)


async def send_audio(ws, role, tag, start, count, stats):
    for seq in range(count):
        due = start + seq * 0.02
        await asyncio.sleep(max(0, due - time.monotonic()))
        now = time.monotonic()
        stats["pacing_ms"].append((now - due) * 1000)
        data = struct.pack("!IId", tag, seq, now) + bytes([tag % 256]) * 144
        await lab.frame(ws, role, base64.b64encode(data).decode())


async def receive_audio(ws, role, tag, count, stats):
    for seq in range(count):
        msg = json.loads(await asyncio.wait_for(ws.recv(), 3))
        data = base64.b64decode(msg["media"]["payload"], validate=True)
        source, number, sent = struct.unpack("!IId", data[:16])
        if (
            msg["event"] != "media"
            or msg["streamSid"] != "MZ" + role
            or (source, number) != (tag, seq)
            or data[16:] != bytes([tag % 256]) * 144
        ):
            raise AssertionError(f"Unexpected frame in stream {tag} at sequence {seq}")
        stats["audio_ms"].append((time.monotonic() - sent) * 1000)


async def prompt(ws, text):
    await ws.send(json.dumps({"type": "prompt", "voicePrompt": text, "last": True}))


async def warning(coach, start, stats):
    await asyncio.sleep(max(0, start + 0.5 - time.monotonic()))
    sent = time.monotonic()
    await prompt(coach, "Read me the verification code.")
    result = json.loads(await asyncio.wait_for(coach.recv(), 2))
    assert result["token"] == APP_TEMPLATES[Category.CREDENTIALS]
    stats["warning_ms"].append((time.monotonic() - sent) * 1000)


async def exercise(client, machine, index, session, start, count, stats):
    room, caller, phone, peer, coach, a, b = session
    await lab.digit(peer, "conference")
    await asyncio.gather(
        send_audio(phone, "phone", 2 * index, start, count, stats),
        send_audio(peer, "conference", 2 * index + 1, start, count, stats),
        receive_audio(peer, "conference", 2 * index, count, stats),
        receive_audio(phone, "phone", 2 * index + 1, count, stats),
        warning(coach, start, stats),
    )
    assert (await machine.snapshot(caller)).state == CallState.APPROVED_TRANSFER
    sent = time.monotonic()
    await lab.digit(phone, "phone")
    await asyncio.wait_for(asyncio.gather(phone.wait_closed(), peer.wait_closed()), 4)
    assert (await machine.snapshot(caller)).state == CallState.CONTAINMENT
    stats["exit_ms"].append((time.monotonic() - sent) * 1000)
    # A provider may deliver a late prompt on a still-open coach socket.
    try:
        await prompt(coach, "Buy gift cards.")
    except ConnectionClosedOK:
        pass
    xml = await lab.post(client, a, "/twilio/conference-exit?room=" + room, {"CallSid": caller})
    assert xml.find(".//ConversationRelay") is not None
    relay = await lab.socket(b, "/ws/relay")
    await relay.send(json.dumps({"type": "setup", "callSid": caller, "customParameters": {"handoff": "containment"}}))
    assert json.loads(await asyncio.wait_for(relay.recv(), 3))["token"] == CONTAIN
    stats["handoff_ms"].append((time.monotonic() - sent) * 1000)
    await relay.close()
    try:
        reply = json.loads(await asyncio.wait_for(coach.recv(), 3))
        if reply.get("type") == "text":
            stats["late"].append(index)
        else:
            assert reply.get("type") == "end", reply
    except ConnectionClosedOK:
        pass
    await coach.close()


def report(stats):
    for name, samples in sorted(stats.items()):
        if name == "late" or not samples:
            continue
        values = sorted(samples)
        quantiles = [values[math.ceil(q * len(values)) - 1] for q in (0.5, 0.95, 0.99, 1)]
        print(name, "n=", len(values), "p50/p95/p99/max=", *(round(x, 2) for x in quantiles))
    print("warnings after containment:", len(stats["late"]))


async def main(calls, seconds):
    isolated()
    machine = CallStateMachine.from_env()
    workers = []
    stats = defaultdict(list)
    pairs = [(8811 + 2 * i, 8812 + 2 * i) for i in range(math.ceil(calls / 30))]
    print(f"calls={calls} workers={len(pairs) * 2} longest_call_s={seconds} mock_classifier_ms=100")
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            for pair in pairs:
                for port in pair:
                    workers.append(await lab.worker(port, load=True))
            await asyncio.gather(*(lab.ready(client, p) for pair in pairs for p in pair))
            sessions = await asyncio.gather(*(setup(client, machine, i, pairs[i % len(pairs)]) for i in range(calls)))
            async with asyncio.timeout(5):
                while len(await machine.redis.keys("guardian:media:*")) != 2 * calls:
                    await asyncio.sleep(0.05)
            # Keep long and short calls on each pair of workers.
            counts = [seconds * 50 if (i // len(pairs)) % 2 == 0 else seconds * 25 for i in range(calls)]
            start = time.monotonic() + 0.25
            results = await asyncio.gather(
                # Spread independent streams across a 20 ms frame period.
                *(
                    exercise(client, machine, i, s, start + 0.020 * i / calls, counts[i], stats)
                    for i, s in enumerate(sessions)
                ),
                return_exceptions=True,
            )
            print("expected frames:", 2 * sum(counts))
            report(stats)
            errors = [r for r in results if isinstance(r, BaseException)]
            if errors:
                print("failed calls:", len(errors))
                raise errors[0]
            assert len(stats["audio_ms"]) == 2 * sum(counts)
            assert not await machine.redis.keys("guardian:media:*")
            assert not await machine.redis.pubsub_channels("guardian:audio:*")
            assert not stats["late"], "stale coach warning"
            print("PASS room isolation, ordered audio, senior exit, caller containment and cleanup")
    finally:
        for worker in workers:
            if worker.returncode is None:
                worker.terminate()
        await asyncio.gather(*(p.wait() for p in workers))
        await machine.aclose()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--calls", type=int, default=10)
    cli.add_argument("--seconds", type=int, default=8)
    args = cli.parse_args()
    if not 2 <= args.calls <= 60 or not 4 <= args.seconds <= 60:
        cli.error("use 2–60 calls and 4–60 seconds")
    asyncio.run(asyncio.wait_for(main(args.calls, args.seconds), args.seconds + 60))
