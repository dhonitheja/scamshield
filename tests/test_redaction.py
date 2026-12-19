import pytest

from backend.app.security import redact

MASKED = [
    "my code is four one one one",
    "it is double five double five",
    "triple zero one",
    "oh one two three",
    "twenty one twenty one",
    "ninety nine ninety nine",
    "4, 1, 1, 1",
    "12/34/56",
    "123.456.789",
    "1 2 3 4",
    "12 34",
    "1\u200b2\u200b3\u200b4",
    "pin FOUR One ONE one",
    "code: double 5 double 5",
]
KEPT = [
    "one two three",
    "twenty one",
    "double five",
    "I am seventy five",
    "call me tomorrow",
    "no money please",
]


@pytest.mark.parametrize("text", MASKED)
def test_masks_code_like_digit_runs(text):
    assert "[redacted]" in redact(text)
    assert redact(redact(text)) == redact(text)


@pytest.mark.parametrize("text", KEPT)
def test_keeps_short_or_plain_text(text):
    assert redact(text) == text
