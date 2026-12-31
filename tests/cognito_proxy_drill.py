"""Explicit offline integration drill. Build the dashboard for localhost first (docs/COGNITO.md)."""

import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from test_cognito import (  # noqa: F401
    CODE,
    LOGIN,
    ORIGIN,
    TOKEN,
    app,
    cognito,
    configured,
    gateway,
    membership,
    CHALLENGE,
)


def test_next_proxy(request, monkeypatch):
    _, stub = request.getfixturevalue("gateway")
    monkeypatch.setattr(cognito, "STREAM_SECONDS", 0.2)
    manifest = json.loads(Path("dashboard/.next/routes-manifest.json").read_text())
    assert "http://127.0.0.1:8000/api/:path*" in json.dumps(manifest["rewrites"])
    with socket.socket() as backend:
        backend.bind(("127.0.0.1", 8000))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False, log_level="warning"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [backend]}, daemon=True)
        worker.start()
        node = subprocess.Popen(
            ["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", "34187"], cwd="dashboard"
        )
        try:
            with httpx.Client(
                base_url="http://127.0.0.1:34187",
                trust_env=False,
                timeout=10,
                headers={"Origin": ORIGIN, "X-ScamShield-Request": "dashboard"},
            ) as browser:
                for _ in range(100):
                    assert node.poll() is None
                    try:
                        if server.started and browser.get("/").status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.2)
                else:
                    raise AssertionError("Local servers unavailable")
                assert node.poll() is None
                assert browser.get("/api/operations").status_code == 401
                configured(stub)
                stub.add_response("initiate_auth", {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": CHALLENGE})
                first = browser.post("/api/session/login", json=LOGIN)
                assert first.json() == {"step": "mfa"}
                # Plain loopback emulates the private hop behind a TLS terminator.
                browser.headers["Cookie"] = cognito.CHALLENGE + "=" + first.cookies[cognito.CHALLENGE]
                stub.add_response(
                    "respond_to_auth_challenge", {"AuthenticationResult": {"AccessToken": TOKEN, "ExpiresIn": 600}}
                )
                membership(stub)
                second = browser.post("/api/session/mfa", json=CODE)
                assert second.json() == {"step": "authenticated"}
                assert "HttpOnly" in second.headers["set-cookie"] and "Secure" in second.headers["set-cookie"]
                browser.headers["Cookie"] = cognito.COOKIE + "=" + second.cookies[cognito.COOKIE]
                membership(stub)
                assert browser.get("/api/operations").json()["control"] == "paused"
                membership(stub)
                assert browser.get("/api/events").status_code == 200
                stub.add_response("global_sign_out", {}, {"AccessToken": TOKEN})
                assert browser.post("/api/session/logout").status_code == 200
                assert browser.get("/api/operations").status_code == 401
                expired = browser.post("/api/session/logout")
                assert expired.status_code == 401
                deleted = expired.headers.get_list("set-cookie")
                for cookie in (cognito.COOKIE, cognito.CHALLENGE):
                    assert any(line.startswith(cookie + "=") and "max-age=0" in line.lower() for line in deleted)
        finally:
            node.terminate()
            node.wait(timeout=10)
            server.should_exit = True
            worker.join(timeout=10)
