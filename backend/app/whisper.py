"""Guardian Whisper policy (Phase 4). Pure code: the model only classifies; this decides whether and when a
fixed, pre-approved whisper plays. Delivery (coach leg, SMS, dashboard) is the caller's job."""

from .classifier import Category

# One calm line per trigger, under 12 words. No caller text ever enters a whisper.
TEMPLATES = {
    Category.CREDENTIALS: "Never read out codes or PINs. Press 9.",
    Category.PAYMENT: "Stop. Gift cards, wires and crypto are scams. Press 9.",
    Category.REMOTE: "Pause. Banks never ask you to install apps. Press 9.",
    Category.SECRECY: "Real officials never demand secrecy. Press 9.",
    Category.URGENCY: "Pressure means scam. Take your time. Press 9.",
}
# The direct app has no proven path for keypad events from another conference leg.
APP_TEMPLATES = {cat: line.removesuffix("Press 9.") + "Hang up." for cat, line in TEMPLATES.items()}
PRIORITY = [Category.CREDENTIALS, Category.PAYMENT, Category.REMOTE, Category.SECRECY, Category.URGENCY]
INTERRUPT = {Category.CREDENTIALS, Category.PAYMENT}  # play even while the senior is speaking
COOLDOWN_SECONDS = 30


def decide(categories, last_played, now, senior_speaking):
    """Return (category, "play" | "queue") for the highest-priority trigger off cooldown, else None.

    `last_played` maps category -> monotonic time of its last whisper; callers update it when one plays.
    """
    for cat in PRIORITY:
        if cat in categories and now - last_played.get(cat, -COOLDOWN_SECONDS) >= COOLDOWN_SECONDS:
            return cat, ("queue" if senior_speaking and cat not in INTERRUPT else "play")
    return None
