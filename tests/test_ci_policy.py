"""Offline checks for the workflow's local supply-chain policy."""

import re
from pathlib import Path


def test_ci_actions_are_pinned_and_retired_runtimes_stay_removed():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    refs = re.findall(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)", workflow, re.MULTILINE)
    assert refs
    retired = {
        "ff98106e4c7b2bc287b24eaf42907196329070c7",
        "11d5960a326750d5838078e36cf38b85af677262",
        "a26af69be951a213d495a4c3e4e4022e16d87065",
        "49933ea5288caeca8642d1e84afbd3f7d6820020",
    }
    for ref in refs:
        if ref.startswith("./"):
            continue
        action, _, sha = ref.partition("@")
        assert re.fullmatch("[a-f0-9]{40}", sha), action
        assert sha not in retired, action
    assert "ACTIONS_ALLOW_USE_UNSECURE_NODE_VERSION" not in workflow
