from xml.etree import ElementTree as ET
import pytest
from backend.app import languages, config
from backend.app.security import redact
from backend.app.whisper import TEMPLATES
from backend.app.ws_relay import liveness_passed


@pytest.mark.parametrize("code", ["te", "hi", "es"])
def test_pack(code, monkeypatch):
    monkeypatch.setenv("VOICE_AUTO_DETECT", "1")
    monkeypatch.setenv("SENIOR_LANGUAGE", code)
    relay = ET.Element("ConversationRelay")
    languages.configure(relay, coach=True)
    assert relay.get("ttsLanguage") == languages.LOCALES[code]
    assert relay.get("transcriptionLanguage") == "multi"
    assert relay.get("transcriptionProvider") == "Deepgram"
    for category in TEMPLATES:
        for can_exit in (True, False):
            msg = languages.warning(category, "", can_exit=can_exit)
            assert msg.endswith(languages.COPY[code]["nine" if can_exit else "hang"])
    phrase = languages.challenge(code)
    assert liveness_passed(phrase, redact(phrase), 1)
    assert not liveness_passed(phrase, phrase, 21)
    assert not liveness_passed(phrase, "", 1)


@pytest.mark.parametrize(
    "digits", ["एक दो तीन चार", "ఒకటి రెండు మూడు నాలుగు", "uno dos tres cuatro", "uno दो three 4", "12 तीन चार"]
)
def test_spoken_code(digits):
    assert redact(digits) == "[redacted]"


def test_invalid_language(monkeypatch):
    monkeypatch.setenv("SENIOR_LANGUAGE", "unknown")
    with pytest.raises(RuntimeError):
        config.validate_startup()
