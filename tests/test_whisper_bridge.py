"""Guardian Whisper bridge (ADR-027): conference transfer, senior and coach legs, coach socket. Twilio is mocked."""

import re
from unittest.mock import Mock

import pytest
from fakeredis.aioredis import FakeRedis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from backend.app import twilio_webhooks as hooks
from backend.app import whisper_bridge as bridge
from backend.app.classifier import POLICY_VERSION, Category, Classification, Signal
from backend.app.main import app
from backend.app.state_machine import CallState, CallStateMachine
from backend.app.whisper import TEMPLATES

ORIGIN = "https://demo.test"
CALLER = "CA" + "1" * 32
SENIOR = "CA" + "2" * 32
COACH_LEG = "CA" + "4" * 32
CONF = "CF" + "3" * 32
WS = "wss://demo.test/ws/whisper"


def sign(url, fields=None):
    return {"X-Twilio-Signature": RequestValidator("secret").compute_signature(url, fields or {})}


def classified(category, quote):
    async def classify(turn_id, turns):
        signal = Signal(category=category, quote=quote, turn_id=turn_id)
        return Classification(turn_id=turn_id, policy_version=POLICY_VERSION, uncertainty_note="", signals=[signal])

    return classify


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("COACH_APP_SID", raising=False)
    for key, value in {
        "PUBLIC_BASE_URL": ORIGIN,
        "TWILIO_AUTH_TOKEN": "secret",
        "TWILIO_PHONE_NUMBER": "+14155550001",
        "SENIOR_PHONE_NUMBER": "+14155550003",
        "WHISPER_BRIDGE": "1",
        "COACH_SIP_URI": "sip:coach@scamshield.sip.twilio.com",
        "COACH_SIP_USERNAME": "coach",
        "COACH_SIP_PASSWORD": "test-only",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("CAREGIVER_PHONE_NUMBER", raising=False)
    machine = CallStateMachine(FakeRedis())
    monkeypatch.setattr(CallStateMachine, "from_env", lambda: machine)
    update, create = Mock(), Mock(return_value=SENIOR)
    monkeypatch.setattr(hooks, "update_call", update)
    monkeypatch.setattr(bridge, "create_participant", create)
    with TestClient(app) as client:
        call = client.portal.call

        async def transferred():
            await machine.start(CALLER)
            await machine.apply_risk(CALLER, await machine.begin_turn(CALLER), 10)
            await hooks.transfer_call(machine, CALLER, await machine.issue_approval(CALLER))

        async def state():
            return (await machine.snapshot(CALLER)).state

        def post(path, fields, query=""):
            return client.post(path + query, data=fields, headers=sign(f"{ORIGIN}{path}{query}", fields))

        yield {
            "client": client,
            "machine": machine,
            "call": call,
            "post": post,
            "update": update,
            "create": create,
            "transfer": lambda: call(transferred),
            "state": lambda: call(state),
        }


def room_of(env):
    return re.search(r"<Conference[^>]*>([0-9a-f]{32})</Conference>", env["update"].call_args.kwargs["twiml"])[1]


def join(env, room, label, sid):
    fields = {
        "FriendlyName": room,
        "StatusCallbackEvent": "participant-join",
        "ParticipantLabel": label,
        "CallSid": sid,
        "ConferenceSid": CONF,
    }
    return env["post"]("/twilio/conference", fields)


def setup(ws, room):
    ws.send_json({"type": "setup", "callSid": COACH_LEG, "customParameters": {"room": room}})


def test_flag_off_keeps_cold_dial_and_closes_routes(env, monkeypatch):
    monkeypatch.delenv("WHISPER_BRIDGE")
    env["transfer"]()
    twiml = env["update"].call_args.kwargs["twiml"]
    assert "<Dial>+14155550003</Dial>" in twiml and "Conference" not in twiml
    for path in ("/twilio/conference", "/twilio/senior-leg", "/twilio/whisper"):
        assert env["post"](path, {"CallSid": CALLER}).status_code == 404
    with pytest.raises(WebSocketDisconnect), env["client"].websocket_connect("/ws/whisper", headers=sign(WS)):
        pass


def test_transfer_puts_caller_in_opaque_room(env):
    env["transfer"]()
    twiml = env["update"].call_args.kwargs["twiml"]
    room = room_of(env)
    assert 'participantLabel="caller"' in twiml and 'endConferenceOnExit="true"' in twiml
    assert "+14155550003" not in twiml  # the senior is dialed only after the caller joins
    assert env["call"](bridge.caller_for, env["machine"], room) == CALLER
    assert env["state"]() == CallState.APPROVED_TRANSFER


def test_failed_transfer_forgets_room(env):
    env["update"].side_effect = RuntimeError("twilio down")
    with pytest.raises(hooks.TwilioCallError):
        env["transfer"]()
    assert env["state"]() == CallState.SCREENING
    assert env["call"](env["machine"].redis.keys, hooks.ROOM_PREFIX + "*") == []


def test_pause_before_caller_join_prevents_dial(env, monkeypatch):
    from backend.app import transfer_guard

    monkeypatch.setenv("TRANSFER_GUARD", "1")
    redis = env["machine"].redis
    env["call"](transfer_guard.operate, redis, "enable")
    env["transfer"]()
    room = room_of(env)
    env["call"](transfer_guard.operate, redis, "pause")
    assert join(env, room, "caller", CALLER).status_code == 204
    env["create"].assert_not_called()
    assert env["state"]() == CallState.SCREENING


def test_fixed_warning_when_ai_fails(env, monkeypatch):
    from unittest.mock import AsyncMock
    from backend.app import ai_guard, languages

    monkeypatch.setenv("AI_GUARD", "1")
    monkeypatch.setenv("SENIOR_LANGUAGE", "te")
    monkeypatch.setattr(bridge, "classify_turn", AsyncMock(side_effect=TimeoutError))
    notice = AsyncMock()
    monkeypatch.setattr(ai_guard, "notify", notice)
    env["transfer"]()
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "prompt", "last": True, "voicePrompt": "untrusted caller"})
        msg = ws.receive_json()
        assert msg["token"] == languages.OUTAGE["te"] and msg["lang"] == "te-IN"
    notice.assert_awaited_once()


def test_caller_join_dials_senior_once(env):
    env["transfer"]()
    room = room_of(env)
    for _ in range(2):  # Twilio retries a callback: the senior is still dialed once
        assert join(env, room, "caller", CALLER).status_code == 204
    [call] = env["create"].call_args_list
    assert call.args == (CONF,) and call.kwargs["label"] == "senior" and call.kwargs["to"] == "+14155550003"
    assert call.kwargs["status_callback"] == f"{ORIGIN}/twilio/senior-leg?room={room}"


def test_unknown_room_or_wrong_caller_does_nothing(env):
    env["transfer"]()
    join(env, room_of(env), "caller", "CA" + "f" * 32)
    join(env, "0" * 32, "caller", CALLER)
    join(env, "../etc", "senior", SENIOR)
    env["create"].assert_not_called()


def test_app_coach(env, monkeypatch):
    app_sid = "AP" + "a" * 32
    monkeypatch.setenv("COACH_APP_SID", app_sid)
    env["transfer"]()
    room = room_of(env)
    join(env, room, "senior", SENIOR)
    args = env["create"].call_args.kwargs
    assert args["to"] == f"app:{app_sid}?coachRoom={room}"
    assert "sip_auth_password" not in args and args["call_sid_to_coach"] == SENIOR
    assert "ConversationRelay" in env["post"]("/twilio/whisper", {"coachRoom": room}).text
    assert "<Hangup" in env["post"]("/twilio/whisper", {"coachRoom": "0" * 32}).text
    monkeypatch.setenv("COACH_APP_SID", "bad")
    assert bridge.coach_destination(room) is None


def test_senior_join_adds_coach_only_the_senior_hears(env):
    env["transfer"]()
    room = room_of(env)
    join(env, room, "senior", SENIOR)
    join(env, room, "senior", SENIOR)
    [call] = env["create"].call_args_list
    assert call.kwargs["coaching"] is True and call.kwargs["call_sid_to_coach"] == SENIOR
    assert call.kwargs["to"] == f"sip:coach@scamshield.sip.twilio.com?X-Room={room}"
    assert call.kwargs["sip_auth_username"] == "coach"
    assert call.kwargs["sip_auth_password"] == "test-only"


def test_missing_coach_password_skips_sip_call(env, monkeypatch):
    monkeypatch.delenv("COACH_SIP_PASSWORD")
    env["transfer"]()
    join(env, room_of(env), "senior", SENIOR)
    env["create"].assert_not_called()


def test_coach_failure_or_bad_sip_uri_leaves_call_running(env, monkeypatch):
    env["transfer"]()
    room = room_of(env)
    env["create"].side_effect = RuntimeError("twilio down")
    assert join(env, room, "senior", SENIOR).status_code == 204
    assert env["state"]() == CallState.APPROVED_TRANSFER
    env["create"].reset_mock()
    monkeypatch.setenv("COACH_SIP_URI", "sip:coach@x.test;transport=tcp")  # rejected format
    env["call"](env["machine"].redis.delete, f"{hooks.ROOM_PREFIX}{room}:coach")
    join(env, room, "senior", SENIOR)
    env["create"].assert_not_called()


def test_senior_dial_failure_returns_caller_to_screening(env):
    env["transfer"]()
    env["create"].side_effect = RuntimeError("twilio down")
    join(env, room_of(env), "caller", CALLER)
    assert env["state"]() == CallState.SCREENING
    assert "wss://demo.test/ws/relay" in env["update"].call_args.kwargs["twiml"]


def test_unanswered_senior_resumes_screening_once(env):
    env["transfer"]()
    room = room_of(env)
    assert env["post"]("/twilio/senior-leg", {"CallStatus": "completed"}, f"?room={room}").status_code == 204
    assert env["state"]() == CallState.APPROVED_TRANSFER  # a normal hang-up is not a resume
    for _ in range(2):
        env["post"]("/twilio/senior-leg", {"CallStatus": "no-answer"}, f"?room={room}")
    assert env["state"]() == CallState.SCREENING
    assert env["update"].call_count == 2  # the transfer, then one return to the relay


def test_unsigned_callbacks_rejected(env):
    assert env["client"].post("/twilio/conference", data={"FriendlyName": "0" * 32}).status_code == 403
    assert env["client"].post("/twilio/whisper", data={"SipHeader_X-Room": "0" * 32}).status_code == 403


def test_sip_webhook_connects_relay_only_for_active_room(env):
    env["transfer"]()
    room = room_of(env)
    good = env["post"]("/twilio/whisper", {"SipHeader_X-Room": room}).text
    assert f'url="{WS}"' in good and f'name="room" value="{room}"' in good
    env["post"]("/twilio/conference", {"FriendlyName": room, "StatusCallbackEvent": "conference-end"})
    bad = env["post"]("/twilio/whisper", {"SipHeader_X-Room": room}).text
    assert "<Hangup" in bad and "ConversationRelay" not in bad


def test_conference_end_clears_room_after_containment(env):
    env["transfer"]()
    room = room_of(env)
    env["call"](env["machine"].escalate, CALLER)  # senior pressed 9: state leaves APPROVED_TRANSFER
    env["post"]("/twilio/conference", {"FriendlyName": room, "StatusCallbackEvent": "conference-end"})
    assert env["call"](env["machine"].redis.get, hooks.ROOM_PREFIX + room) is None


@pytest.mark.parametrize("room", ["<x>", "a" * 32])
def test_invalid_or_unknown_room_hangs_up(env, room):
    assert "<Hangup" in env["post"]("/twilio/whisper", {"SipHeader_X-Room": room}).text


def test_delayed_join_after_containment_cannot_dial_or_start_relay(env):
    env["transfer"]()
    room = room_of(env)
    env["call"](env["machine"].escalate, CALLER)
    join(env, room, "caller", CALLER)
    join(env, room, "senior", SENIOR)
    env["create"].assert_not_called()
    assert "<Hangup" in env["post"]("/twilio/whisper", {"SipHeader_X-Room": room}).text


def test_coach_socket_refuses_bad_signature_and_unknown_room(env):
    with (
        pytest.raises(WebSocketDisconnect),
        env["client"].websocket_connect("/ws/whisper", headers={"X-Twilio-Signature": "bad"}),
    ):
        pass
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, "0" * 32)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


@pytest.mark.parametrize(
    "code,locale,ending",
    [("te", "te-IN", "తొమ్మిది నొక్కండి."), ("hi", "hi-IN", "नौ दबाइए।"), ("es", "es-ES", "Pulse nueve.")],
)
def test_senior_language_is_independent(env, monkeypatch, code, locale, ending):
    monkeypatch.setenv("SENIOR_LANGUAGE", code)
    monkeypatch.setenv("VOICE_AUTO_DETECT", "1")
    env["transfer"]()
    monkeypatch.setattr(bridge, "classify_turn", classified(Category.PAYMENT, "buy gift cards"))
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "prompt", "lang": "en", "voicePrompt": "buy gift cards", "last": True})
        msg = ws.receive_json()
        assert msg["lang"] == locale and msg["token"].endswith(ending)
        assert "gift cards" not in msg["token"]


@pytest.mark.parametrize("mode", ["off", "capture", "unavailable"])
def test_coach_whispers_fixed_template_never_caller_text(env, monkeypatch, mode):
    from backend.vault import capture

    recorder = capture.Recorder()
    if mode != "off":
        monkeypatch.setattr(capture, "_active", recorder)
        capture.record(CALLER, "start", attestation="unknown")
        if mode == "unavailable":
            monkeypatch.setattr(recorder, "add", Mock(side_effect=RuntimeError("capture failed")))
    env["transfer"]()
    monkeypatch.setattr(bridge, "classify_turn", classified(Category.PAYMENT, "buy gift cards"))
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "prompt", "voicePrompt": "Grandma, buy gift cards, code 123456", "last": True})
        msg = ws.receive_json()
    assert msg["token"] == TEMPLATES[Category.PAYMENT]
    assert "Grandma" not in msg["token"] and "123456" not in msg["token"]
    assert env["state"]() == CallState.APPROVED_TRANSFER  # whispers never change the score or the call
    if mode == "capture":
        events = next(iter(recorder.buffer.values())).events
        assert events[-1]["data"]["action"] == "whisper"
        assert events[-1]["data"]["outcome"] == "sent"
        assert "Grandma" not in str(events) and "123456" not in str(events)


def test_app_warning_does_not_depend_on_conference_keypad(env, monkeypatch):
    monkeypatch.setenv("COACH_APP_SID", "AP" + "a" * 32)
    env["transfer"]()
    monkeypatch.setattr(bridge, "classify_turn", classified(Category.CREDENTIALS, "verification code"))
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "prompt", "voicePrompt": "Read the verification code", "last": True})
        assert ws.receive_json()["token"] == "Never read out codes or PINs. Hang up."


def test_coach_ignores_ungrounded_signal(env, monkeypatch):
    env["transfer"]()
    # The model claims a quote the turn does not contain: verify() drops it, so nothing plays.
    monkeypatch.setattr(bridge, "classify_turn", classified(Category.CREDENTIALS, "read me your PIN"))
    monkeypatch.setattr(bridge, "COACH_SECONDS", 0.5)
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "prompt", "voicePrompt": "how is the weather", "last": True})
        assert ws.receive_json() == {"type": "end"}


def test_coach_dtmf_nine_hands_caller_to_containment(env):
    env["transfer"]()
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room_of(env))
        ws.send_json({"type": "dtmf", "digit": "9"})
        ws.send_json({"type": "dtmf", "digit": "9"})  # repeated 9 does nothing more
        ws.send_json({"type": "dtmf", "digit": "5"})
    assert env["state"]() == CallState.CONTAINMENT
    assert "wss://demo.test/ws/relay" in env["update"].call_args.kwargs["twiml"]
    assert env["update"].call_count == 2


@pytest.mark.parametrize("change", ["contain", "delete", "remap"])
def test_coach_rechecks_room_after_classification(env, monkeypatch, change):
    env["transfer"]()
    room = room_of(env)
    machine = env["machine"]
    calls = []

    async def slow_classify(turn_id, turns):
        calls.append(turn_id)
        if change == "contain":
            await machine.escalate(CALLER)
        elif change == "delete":
            await machine.redis.delete(hooks.ROOM_PREFIX + room)
        else:
            await machine.redis.set(hooks.ROOM_PREFIX + room, SENIOR)
        return await classified(Category.PAYMENT, "gift cards")(turn_id, turns)

    monkeypatch.setattr(bridge, "classify_turn", slow_classify)
    monkeypatch.setattr(bridge, "COACH_SECONDS", 0.5)
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as ws:
        setup(ws, room)
        ws.send_json({"type": "prompt", "last": True, "voicePrompt": "buy gift cards"})
        assert ws.receive_json() == {"type": "end"}
    assert calls == [1]


def media_start(env, room, role, sid):
    ticket = ("a" if role == "phone" else "b") * 32
    env["call"](env["machine"].redis.set, "guardian:link:" + ticket, f"{room}:{role}")
    fields = {"mediaLink": ticket, "CallSid": sid}
    xml = env["post"]("/twilio/whisper", fields).text
    assert "<Stream" not in env["post"]("/twilio/whisper", fields).text
    token = re.search(r'value="([0-9a-f]{32})"', xml)[1]
    return {
        "event": "start",
        "start": {"callSid": sid, "streamSid": "MZ" + role, "customParameters": {"ticket": token}},
    }


@pytest.mark.parametrize("stale", ["room", "lease"])
def test_stale_media_cannot_commit_exit(env, stale):
    env["transfer"]()
    room = room_of(env)
    room_key = hooks.ROOM_PREFIX + room
    lease = bridge.senior_media.lease_key(room, "phone")
    machine = env["machine"]

    async def check():
        await machine.redis.set(lease, b"replacement" if stale == "lease" else b"owner")
        if stale == "room":
            await machine.redis.set(room_key, SENIOR)
        with pytest.raises(ValueError, match="authorization changed"):
            await machine.escalate(CALLER, media_exit=(room_key, lease, b"owner"))
        assert not await machine.redis.exists(f"{room_key}:exit:{CALLER}")

    env["call"](check)
    assert env["state"]() == CallState.APPROVED_TRANSFER


def test_only_senior_media_can_trigger_containment(env, monkeypatch):
    monkeypatch.setenv("SENIOR_MEDIA_BRIDGE", "1")
    env["transfer"]()
    room = room_of(env)
    path = bridge.senior_media.PATH
    headers = sign(bridge.senior_media.url())
    disconnect = bridge.senior_media.disconnect
    at_close = []

    async def observe_disconnect(ws):
        machine = env["machine"]
        ttl = await machine.redis.ttl(f"{hooks.ROOM_PREFIX}{room}:exit:{CALLER}")
        at_close.append((ttl, (await machine.snapshot(CALLER)).state))
        await disconnect(ws)

    monkeypatch.setattr(bridge.senior_media, "disconnect", observe_disconnect)
    with env["client"].websocket_connect("/ws/whisper", headers=sign(WS)) as coach:
        setup(coach, room)
        coach.send_json({"type": "dtmf", "digit": "9"})
    with (
        env["client"].websocket_connect(path, headers=headers) as phone,
        env["client"].websocket_connect(path, headers=headers) as peer,
    ):
        phone.send_json(media_start(env, room, "phone", SENIOR))
        peer.send_json(media_start(env, room, "conference", COACH_LEG))
        peer.send_json({"event": "dtmf", "streamSid": "MZconference", "dtmf": {"digit": "9"}})
        phone.send_json({"event": "dtmf", "streamSid": "MZphone", "dtmf": {"digit": "5"}})
        for source, target, src, dst in [(phone, peer, "phone", "conference"), (peer, phone, "conference", "phone")]:
            source.send_json({"event": "media", "streamSid": "MZ" + src, "media": {"payload": "AQ=="}})
            assert target.receive_json() == {"event": "media", "streamSid": "MZ" + dst, "media": {"payload": "AQ=="}}
        assert env["state"]() == CallState.APPROVED_TRANSFER
        phone.send_json({"event": "dtmf", "streamSid": "MZphone", "dtmf": {"digit": "9"}})
        assert phone.receive()["type"] == "websocket.close"
        assert 0 < at_close[0][0] <= 60 and at_close[0][1] == CallState.CONTAINMENT
        assert peer.receive()["type"] == "websocket.close"
        assert env["state"]() == CallState.CONTAINMENT
        assert env["update"].call_count == 1  # no racing REST redirect
    assert not env["call"](env["machine"].redis.keys, "guardian:media:*")
    assert f"/twilio/conference-exit?room={room}" in env["update"].call_args.kwargs["twiml"]
    env["call"](env["machine"].redis.delete, hooks.ROOM_PREFIX + room)
    path = "/twilio/conference-exit"
    query = f"?room={room}"
    assert env["client"].post(path + query, data={"CallSid": CALLER}).status_code == 403
    assert "<Hangup" in env["post"](path, {"CallSid": SENIOR}, query).text
    assert "<Hangup" in env["post"](path, {"CallSid": CALLER}, "?room=" + "0" * 32).text
    assert 'name="handoff" value="containment"' in env["post"](path, {"CallSid": CALLER}, query).text
    assert "<Hangup" in env["post"](path, {"CallSid": CALLER}, query).text
    from backend.app.ws_relay import CONTAIN

    with env["client"].websocket_connect("/ws/relay", headers=sign("wss://demo.test/ws/relay")) as ws:
        ws.send_json({"type": "setup", "callSid": CALLER, "customParameters": {"handoff": "containment"}})
        assert ws.receive_json()["token"] == CONTAIN


def test_expired_handoff_never_restarts_screening(env):
    with env["client"].websocket_connect("/ws/relay", headers=sign("wss://demo.test/ws/relay")) as ws:
        ws.send_json({"type": "setup", "callSid": CALLER, "customParameters": {"handoff": "containment"}})
        assert ws.receive()["code"] == 1008
    with pytest.raises(KeyError):
        env["state"]()


def test_normal_conference_exit_hangs_up(env, monkeypatch):
    monkeypatch.setenv("SENIOR_MEDIA_BRIDGE", "1")
    env["transfer"]()
    room = room_of(env)
    path = "/twilio/conference-exit"
    query = f"?room={room}"
    assert "<Hangup" in env["post"](path, {"CallSid": CALLER}, query).text
    env["call"](env["machine"].redis.set, f"{hooks.ROOM_PREFIX}{room}:exit:{CALLER}", "1")
    assert "<Hangup" in env["post"](path, {"CallSid": CALLER}, query).text
    monkeypatch.delenv("SENIOR_MEDIA_BRIDGE")
    assert env["post"](path, {"CallSid": CALLER}, query).status_code == 404


def test_media_rejects_wrong_call(env, monkeypatch):
    monkeypatch.setenv("SENIOR_MEDIA_BRIDGE", "1")
    env["transfer"]()
    start = media_start(env, room_of(env), "phone", SENIOR)
    start["start"]["callSid"] = CALLER
    with env["client"].websocket_connect(bridge.senior_media.PATH, headers=sign(bridge.senior_media.url())) as ws:
        ws.send_json(start)
        assert ws.receive()["type"] == "websocket.close"
    assert not env["call"](env["machine"].redis.keys, "guardian:media:*")


def test_media_stale_owner_cannot_renew_or_delete_successor(env):
    media = bridge.senior_media
    redis = env["machine"].redis
    key = media.lease_key("a" * 32, "phone")

    async def replace():
        await redis.set(key, b"old", ex=1)
        assert await media.maintain(redis, key, b"old")
        assert await redis.ttl(key) >= media.LEASE_SECONDS - 1
        await redis.set(key, b"new", ex=30)
        assert not await media.maintain(redis, key, b"old")
        assert not await media.maintain(redis, key, b"old", release=True)
        assert await redis.get(key) == b"new"
        assert await redis.ttl(key) > media.LEASE_SECONDS
        assert await media.maintain(redis, key, b"new", release=True)
        assert await redis.get(key) is None

    env["call"](replace)


def test_media_missing_peer_expires_without_containment(env, monkeypatch):
    monkeypatch.setenv("SENIOR_MEDIA_BRIDGE", "1")
    media = bridge.senior_media
    monkeypatch.setattr(media, "PAIR_SECONDS", 0.15)
    env["transfer"]()
    room = room_of(env)
    with env["client"].websocket_connect(media.PATH, headers=sign(media.url())) as ws:
        ws.send_json(media_start(env, room, "phone", SENIOR))
        assert ws.receive()["type"] == "websocket.close"
    assert env["state"]() == CallState.APPROVED_TRANSFER
    assert not env["call"](env["machine"].redis.keys, "guardian:media:*")


def test_media_room_revoked_ends_both_connections(env, monkeypatch):
    monkeypatch.setenv("SENIOR_MEDIA_BRIDGE", "1")
    media = bridge.senior_media
    env["transfer"]()
    room = room_of(env)
    headers = sign(media.url())
    with (
        env["client"].websocket_connect(media.PATH, headers=headers) as phone,
        env["client"].websocket_connect(media.PATH, headers=headers) as conference,
    ):
        phone.send_json(media_start(env, room, "phone", SENIOR))
        conference.send_json(media_start(env, room, "conference", COACH_LEG))
        phone.send_json({"event": "media", "streamSid": "MZphone", "media": {"payload": "AQ=="}})
        assert conference.receive_json()["streamSid"] == "MZconference"
        env["call"](env["machine"].redis.delete, hooks.ROOM_PREFIX + room)
        assert phone.receive()["type"] == "websocket.close"
        assert conference.receive()["type"] == "websocket.close"
    assert not env["call"](env["machine"].redis.keys, "guardian:media:*")
