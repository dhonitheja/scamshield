import pytest

from backend.app import ws_relay


@pytest.fixture(autouse=True)
def _no_liveness_by_default(monkeypatch):
    """Tests written before Phase 5 assume the first Review reply is CLARIFY; liveness tests opt back in."""
    monkeypatch.setattr(ws_relay, "LIVENESS", False)
