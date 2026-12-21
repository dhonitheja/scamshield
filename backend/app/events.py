"""Replayable Redis stream of redacted dashboard call events."""

import json
from backend.vault.capture import record

from .security import redact

STREAM = "scamshield:dashboard:events"


async def publish_call(machine, sid, snapshot, *, transcript=None, evidence=None):
    record(sid, "assessment", snapshot=snapshot, transcript=transcript, evidence=evidence)
    payload = {
        "callSid": sid,
        "state": snapshot.state,
        "turn_id": snapshot.turn_id,
        "current_risk": snapshot.current_risk,
        "peak_risk": snapshot.peak_risk,
        "rose_active": getattr(snapshot, "rose_active", False),
    }
    if transcript is not None:
        payload["transcript"] = {"role": transcript["role"], "text": redact(transcript["text"])}
    if evidence is not None:
        payload["evidence"] = [
            {"category": s.category.value, "turn_id": s.turn_id, "quote": redact(s.quote)} for s in evidence
        ]
    await machine.redis.xadd(STREAM, {"event": json.dumps(payload)}, maxlen=2000)
