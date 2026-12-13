"""NFR-007 / ADR-018 / US-019 AC-4: .env.example documents every env var and holds no secrets (PLAN-007)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
# os.environ["X"], os.environ.get("X"), os.getenv("X"), twilio_webhooks.phone("X")
READ = re.compile(r"""(?:environ\[|environ\.get\(|getenv\(|\bphone\()\s*["']([A-Z][A-Z0-9_]*)["']""")
ENTRY = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]*)\s*=(.*)$")
SECRET = [
    re.compile(p)
    for p in (
        r"\b(?:AC|SK)[0-9a-fA-F]{32}\b",  # Twilio account / API key SID
        r"\b[0-9a-f]{32}\b",  # Twilio auth token shape
        r"sk-ant-[A-Za-z0-9_\-]{20,}",  # Anthropic key (short "sk-ant-..." placeholder allowed)
    )
]
PHONE = re.compile(r"\+?\d[\d\-\s().]{8,}\d")


def app_env_names():
    # ponytail: regex over source, misses names built dynamically; none exist today.
    return {m for f in (ROOT / "backend" / "app").glob("*.py") for m in READ.findall(f.read_text(encoding="utf-8"))}


def example_entries():
    lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    return dict(m.groups() for m in map(ENTRY.match, lines) if m)


# NFR-007 / US-019 AC-4: every env var the backend reads is listed in .env.example
def test_env_example_lists_every_env_var_read_by_app():
    names = app_env_names()
    assert {"PUBLIC_BASE_URL", "TWILIO_AUTH_TOKEN", "REDIS_URL", "SENIOR_PHONE_NUMBER"} <= names  # scan sanity
    missing = names - example_entries().keys()
    assert not missing, f".env.example is missing: {sorted(missing)}"


# NFR-007 / ADR-018 security: .env.example carries placeholders only, never real-looking secrets or phones
def test_env_example_has_no_real_looking_secrets():
    for name, value in example_entries().items():
        for pattern in SECRET:
            assert not pattern.search(value), f"{name} looks like a real secret"
        for number in PHONE.findall(value):
            digits = re.sub(r"\D", "", number)
            local = digits[1:] if len(digits) == 11 and digits[0] == "1" else digits
            # NANP fictional exchange (NXX-555) or an obvious filler like 0000000000
            assert local[3:6] == "555" or len(set(local)) == 1, f"{name} looks like a real phone number"
