"""Only the isolated synthetic lab. No Twilio calls or production credentials."""

from pathlib import Path
import os
import json
import subprocess
import sys
from playwright.sync_api import sync_playwright, expect
import httpx

BASE = "http://127.0.0.1:3317"
LAB = Path(".vault-local")
DEMO = "SS-2027-0042"


def main():
    token = next(
        line.split("=", 1)[1]
        for line in (LAB / "reader.env").read_text().splitlines()
        if line.startswith("VAULT_ACCESS_TOKEN=")
    )
    assert httpx.get(BASE + "/vault-api/incidents", trust_env=False, timeout=10).status_code == 401
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("VAULT_BROWSER", "chrome"), headless=True)
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.goto(BASE + "/")
        expect(page).to_have_url(BASE + "/vault")
        page.get_by_label("Vault access token").fill(token)
        page.get_by_role("button", name="Open vault").click()
        if os.getenv("VAULT_CHECK_WHISPER") == "1":
            import re

            page.get_by_role("button", name=re.compile("^[a-f0-9]{32}$")).first.click()
            expect(page.get_by_text("Evidence verified", exact=True)).to_be_visible()
            expect(page.get_by_text("guardian · whisper · sent")).to_be_visible()
            expect(page.get_by_text("senior · contain · accepted")).to_be_visible()
            expect(page.get_by_text("Simulate tampering")).to_have_count(0)
        page.get_by_role("button", name="Synthetic · " + DEMO).click()
        expect(page.get_by_text("Evidence verified", exact=True)).to_be_visible()
        expect(page.get_by_text("ML-DSA-65 · Valid")).to_be_visible()
        expect(page.get_by_text("Ed25519 · Valid")).to_be_visible()
        page.get_by_text("Simulate tampering").click()
        expect(page.get_by_text("Verification failed", exact=True)).to_be_visible()
        expect(page.get_by_text("Export signed JSON")).to_have_count(0)
        page.get_by_text("Restore original").click()
        expect(page.get_by_text("Evidence verified", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 375, "height": 812})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        with page.expect_download() as download:
            page.get_by_text("Export signed JSON").click()
        original = LAB / "original.json"
        download.value.save_as(original)
        page.get_by_text("Lock vault").click()
        expect(page.get_by_label("Vault access token")).to_be_visible()
        browser.close()
    text = original.read_text()
    assert all(secret not in text for secret in ("Synthetic Alice", "123456", "CallSid", token))
    bundle = json.loads(text)
    assert bundle["events"][1]["data"]["excerpt"] == "Please read me the six-digit verification code."
    bundle["events"][1]["data"]["risk"] = 0
    changed = LAB / "changed.json"
    changed.write_text(json.dumps(bundle))
    for path, status in [(original, 0), (changed, 1)]:
        result = subprocess.run(
            [sys.executable, "-m", "backend.vault.crypto", str(path), str(LAB / "trust/registry.json"), DEMO, "lab"],
            check=False,
        )
        assert result.returncode == status
    print("PASS: authorization, UI, tamper, restore, mobile width, export, privacy, offline verification")


if __name__ == "__main__":
    main()
