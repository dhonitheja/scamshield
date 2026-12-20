"""Phase 6 judge sandbox: allowlist, proof of work, per-number and hourly caps, scripted call, press 9, summary."""

import logging
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from starlette.websockets import WebSocketDisconnect

from backend.app import sandbox
import test_adversarial
from test_adversarial import signed

system = test_adversarial.system
JUDGE, OTHER = "+12025550111", "+12025550112"


@pytest.fixture
def demo(system, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENABLED", "1")
    monkeypatch.setenv("SANDBOX_ALLOWLIST", f"{JUDGE}, {OTHER}")
    placed, texts = [], []
    monkeypatch.setattr(sandbox, "create_call", lambda number, scenario: placed.append((number, scenario)) or "CA1")
    monkeypatch.setattr(sandbox, "text_judge", lambda number, body: texts.append((number, body)))
    system.placed, system.texts = placed, texts
    return system


def solved(client):
    c = client.get("/sandbox/challenge").json()
    solution = next(str(i) for i in range(10**7) if sandbox.pow_ok(c["nonce"], str(i)))
    return c["nonce"], solution


def ask(client, number=JUDGE, scenario="bank", nonce_solution=None):
    nonce, solution = nonce_solution or solved(client)
    body = {"phone": number, "scenario": scenario, "nonce": nonce, "solution": solution}
    return client.post("/sandbox/call", json=body)


def test_everything_is_off_unless_enabled(system):
    assert system.client.get("/demo").status_code == 404
    assert system.client.get("/sandbox/challenge").status_code == 404
    with pytest.raises(WebSocketDisconnect):
        with system.client.websocket_connect("/ws/sandbox", headers=signed("wss://demo.test/ws/sandbox", {})) as ws:
            ws.receive_json()


def test_page_lists_scenarios_and_dial_in_but_never_the_allowlist(demo):
    page = demo.client.get("/demo").text
    assert all(name in page for name, _ in sandbox.SCENARIOS.values())
    assert test_adversarial.LINE in page and JUDGE not in page


def test_allowlisted_judge_gets_one_call_per_hour(demo):
    assert ask(demo.client).status_code == 202
    assert demo.placed == [(JUDGE, "bank")]
    assert ask(demo.client).status_code == 429  # same number within the hour
    assert len(demo.placed) == 1


@pytest.mark.parametrize(
    ("number", "scenario"), [("+12025550199", "bank"), ("12025550111", "bank"), (JUDGE, "lottery")]
)
def test_unlisted_number_bad_format_or_unknown_scenario_refused(demo, number, scenario):
    response = ask(demo.client, number, scenario)
    assert response.status_code == 403 and "+1202" not in response.text
    assert demo.placed == []


# Review finding: the allowlist was checked before the proof of work, so a free nonce told listed (400) from
# unlisted (403). Without a solved challenge every number now gets the same 400.
def test_allowlist_not_probeable_without_proof_of_work(demo):
    for number in (JUDGE, "+12025550199"):
        assert ask(demo.client, number, nonce_solution=("never-issued", "0")).status_code == 400
    assert demo.placed == []


def test_proof_of_work_is_checked_and_single_use(demo):
    nonce, solution = solved(demo.client)
    assert ask(demo.client, nonce_solution=(nonce, "not-it")).status_code == 400  # wrong answer burns the nonce
    assert ask(demo.client, nonce_solution=(nonce, solution)).status_code == 400
    assert ask(demo.client, nonce_solution=("never-issued", solution)).status_code == 400
    assert demo.placed == []


def test_global_hourly_cap(demo, monkeypatch):
    monkeypatch.setenv("SANDBOX_HOURLY_CAP", "1")
    assert ask(demo.client, JUDGE).status_code == 202
    assert ask(demo.client, OTHER).status_code == 429
    assert ask(demo.client, OTHER).status_code == 429  # the refused number was not locked out for the hour


def test_call_twiml_is_capped_and_listens_for_keypad(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.test")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+12025550103")
    seen = {}
    fake = SimpleNamespace(calls=SimpleNamespace(create=lambda **kw: seen.update(kw) or SimpleNamespace(sid="CA2")))
    monkeypatch.setattr(sandbox, "client", lambda: fake)
    assert sandbox.create_call(JUDGE, "tech") == "CA2"
    relay = ElementTree.fromstring(seen["twiml"]).find("Connect/ConversationRelay")
    assert relay.attrib["url"] == "wss://demo.test/ws/sandbox" and relay.attrib["dtmfDetection"] == "true"
    assert relay.find("Parameter").attrib == {"name": "scenario", "value": "tech"}
    assert (seen["to"], seen["time_limit"]) == (JUDGE, 180)


def connect(client):
    return client.websocket_connect("/ws/sandbox", headers=signed("wss://demo.test/ws/sandbox", {}))


def start(ws, scenario="bank"):
    ws.send_json({"type": "setup", "callSid": "CA1", "to": JUDGE, "customParameters": {"scenario": scenario}})
    assert ws.receive_json()["token"] == sandbox.INTRO


def tokens(ws, n):
    return [ws.receive_json().get("token") for _ in range(n)]


def test_whisper_then_press_9_ends_the_demo_and_texts_a_summary(demo, caplog):
    caplog.set_level(logging.DEBUG)
    with connect(demo.client) as ws:
        start(ws)
        assert tokens(ws, 1) == [sandbox.SCENARIOS["bank"][1][0][0]]
        ws.send_json({"type": "prompt", "voicePrompt": "my secret pin is 4321", "last": True})
        line, whisper = tokens(ws, 2)
        assert whisper == sandbox.GUARD + sandbox.TEMPLATES[sandbox.Category.URGENCY]
        ws.send_json({"type": "dtmf", "digit": "9"})
        assert tokens(ws, 2) == [sandbox.SAFE, sandbox.OUTRO]
        assert ws.receive_json() == {"type": "end"}
    [(number, body)] = demo.texts
    assert number == JUDGE and "1 Guardian warnings" in body and "pressed 9" in body
    assert "4321" not in caplog.text and "secret" not in caplog.text  # judge speech is never read or logged


def test_silent_judge_hears_whole_script_and_outro(demo, monkeypatch):
    monkeypatch.setattr(sandbox, "TURN_SECONDS", 0.01)
    with connect(demo.client) as ws:
        start(ws, "tech")
        spoken = tokens(ws, 4 + 3)  # 4 lines, 3 whispers (remote, urgency, payment)
        assert spoken[-1] == sandbox.GUARD + sandbox.TEMPLATES[sandbox.Category.PAYMENT]
        assert tokens(ws, 1) == [sandbox.OUTRO]
        assert ws.receive_json() == {"type": "end"}
    assert "3 Guardian warnings" in demo.texts[0][1] and "did not press 9" in demo.texts[0][1]


def test_unknown_scenario_or_unsigned_socket_is_refused(demo):
    with pytest.raises(WebSocketDisconnect):
        with demo.client.websocket_connect("/ws/sandbox") as ws:
            ws.receive_json()
    with pytest.raises(WebSocketDisconnect):
        with connect(demo.client) as ws:
            ws.send_json({"type": "setup", "callSid": "CA1", "customParameters": {"scenario": "lottery"}})
            ws.receive_json()


def test_voice_twiml_enables_keypad_digits(system):
    fields = {"CallSid": "CA1"}
    response = system.client.post(
        "/twilio/voice", data=fields, headers=signed("https://demo.test/twilio/voice", fields)
    )
    relay = ElementTree.fromstring(response.content).find("Connect/ConversationRelay")
    assert relay.attrib["dtmfDetection"] == "true"  # without it the safe-word challenge gets no digits
