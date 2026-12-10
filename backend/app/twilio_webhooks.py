from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, Response

from .config import relay_url
from .security import require_twilio_form

router = APIRouter(prefix="/twilio", dependencies=[Depends(require_twilio_form)])


@router.post("/voice")
async def voice() -> Response:
    twiml = ET.Element("Response")
    connect = ET.SubElement(twiml, "Connect")
    ET.SubElement(connect, "ConversationRelay", url=relay_url(), interruptible="speech")
    return Response(ET.tostring(twiml, encoding="utf-8"), media_type="application/xml")


@router.post("/status", status_code=204)
async def status() -> Response:
    return Response(status_code=204)
