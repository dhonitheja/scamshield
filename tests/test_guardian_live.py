"""Exercise the supervised test's real SDK request builder without sending calls."""

from unittest.mock import Mock

import pytest
from twilio.http.response import Response
from twilio.rest import Client

from scripts.guardian_live import dial_participant

ROOM = "a" * 32


@pytest.mark.parametrize("label,destination", [("caller", "client:guardian_test"), ("senior", "+12025550103")])
def test_dial_participant(label, destination):
    transport = Mock()
    transport.request.return_value = Response(201, '{"call_sid":"CAexample"}')
    client = Client("AC" + "0" * 32, "test", http_client=transport)
    assert dial_participant(client, ROOM, label, "+12025550101", destination) == "CAexample"
    request = transport.request.call_args
    method, url = request.args
    assert method == "POST" and url.endswith(f"/Conferences/{ROOM}/Participants.json")
    fields = request.kwargs["data"]
    assert fields["To"] == destination and fields["Label"] == label
    assert fields["From"] == "+12025550101" and "Twiml" not in fields
    assert int(fields["Timeout"]) == 20 and int(fields["TimeLimit"]) == 85
    assert fields["EndConferenceOnExit"] and fields["StartConferenceOnEnter"]


@pytest.mark.parametrize("room,label", [(ROOM, "coach"), ("../other", "caller"), ("<Dial/>", "senior")])
def test_reject_invalid_room_or_role_before_dialing(room, label):
    client = Mock()
    with pytest.raises(ValueError):
        dial_participant(client, room, label, "source", "destination")
    client.conferences.assert_not_called()
