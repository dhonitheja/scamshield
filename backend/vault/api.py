"""Read-only evidence service. No credentials for live calls, signing or retention."""

import hashlib
import hmac
import logging
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
import psycopg
from .crypto import parse, trusted_registry, verify
from .profile import DEMO
from .store import connect

log = logging.getLogger("uvicorn.error")


def authorize(request: Request):
    header = request.headers.get("authorization", "")
    expected = os.environ.get("VAULT_ACCESS_TOKEN", "")
    if (
        len(request.headers.getlist("authorization")) != 1
        or len(expected.strip()) < 32
        or expected.lower().startswith("changeme")
        or not hmac.compare_digest(header.encode(), ("Bearer " + expected).encode())
    ):
        raise HTTPException(401, "Evidence credentials required")
    return os.environ["VAULT_OWNER"]


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def privacy(request, call_next):
    try:
        response = await call_next(request)
    except (psycopg.Error, OSError, ValueError, RecursionError, RuntimeError):
        response = Response(status_code=503)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/vault-api/incidents")
def incidents(owner=Depends(authorize)):
    with connect() as db:
        rows = db.execute(
            "SELECT incident,captured FROM incidents WHERE owner=%s AND expires>now() ORDER BY captured DESC LIMIT 100",
            (owner,),
        ).fetchall()
    log.info("event=vault_list")
    return [dict(incident=r[0], captured=r[1]) for r in rows]


def read(incident, owner):
    with connect() as db:
        row = db.execute(
            "SELECT body FROM incidents WHERE owner=%s AND incident=%s AND expires>now()", (owner, incident)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Evidence unavailable")
    log.info("event=vault_read ref=%s", hashlib.sha256(incident.encode()).hexdigest()[:12])
    return bytes(row[0])


@app.get("/vault-api/incidents/{incident}")
def inspect(incident: str, tamper: bool = False, owner=Depends(authorize)):
    bundle = parse(read(incident, owner))
    trust = trusted_registry(Path("/trust/registry.json").read_bytes())
    if tamper:
        if incident != DEMO:
            raise HTTPException(403, "Synthetic fixture only")
        if not verify(bundle, trust, incident, owner)["verified"]:
            raise HTTPException(409, "Unverified source")
        bundle["events"][1]["data"]["excerpt"] = "Send the money now."
    result = verify(bundle, trust, incident, owner)
    return {"result": result, "bundle": bundle if result["verified"] or tamper else None}


@app.get("/vault-api/incidents/{incident}/export")
def export(incident: str, owner=Depends(authorize)):
    raw = read(incident, owner)
    if not verify(parse(raw), trusted_registry(Path("/trust/registry.json").read_bytes()), incident, owner)["verified"]:
        raise HTTPException(409, "Unverified incident")
    log.info("event=vault_export")
    return Response(
        raw, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="evidence.json"'}
    )
