from backend.app.classifier import Category
from backend.app.whisper import COOLDOWN_SECONDS, TEMPLATES, decide


def test_templates_are_short_and_end_with_press_9():
    for text in TEMPLATES.values():
        assert len(text.split()) < 12 and text.endswith("Press 9.")


def test_each_trigger_plays_its_template_and_non_triggers_stay_silent():
    for cat in TEMPLATES:
        assert decide({cat}, {}, 100, False) == (cat, "play")
    assert decide({Category.AUTHORITY, Category.FAMILY}, {}, 100, False) is None


def test_priority_and_cooldown():
    both = {Category.URGENCY, Category.CREDENTIALS}
    assert decide(both, {}, 100, False)[0] == Category.CREDENTIALS
    assert decide(both, {Category.CREDENTIALS: 100}, 110, False)[0] == Category.URGENCY  # first on cooldown
    assert decide({Category.URGENCY}, {Category.URGENCY: 100}, 100 + COOLDOWN_SECONDS - 1, False) is None
    assert decide({Category.URGENCY}, {Category.URGENCY: 100}, 100 + COOLDOWN_SECONDS, False) is not None


def test_queue_while_speaking_except_code_and_payment():
    assert decide({Category.REMOTE}, {}, 100, True) == (Category.REMOTE, "queue")
    assert decide({Category.CREDENTIALS}, {}, 100, True) == (Category.CREDENTIALS, "play")
    assert decide({Category.PAYMENT}, {}, 100, True) == (Category.PAYMENT, "play")
