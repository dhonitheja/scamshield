#!/bin/sh
# Exercise the managed deployment settings without a public endpoint or real credentials.
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
stack() {
    docker compose -p "shield-tls-$$" -f compose.yaml -f compose.production.yaml -f compose.managed-state.yaml -f compose.production-test.yaml -f compose.tls-test.yaml "$@"
}
stack config --format json | python -c '
import json,sys
c=json.load(sys.stdin)
assert all(n.get("internal") for n in c["networks"].values())
assert not any(s.get("ports") for s in c["services"].values())
assert "redis" not in c["services"]
env=c["services"]["backend"]["environment"]
assert env["TWILIO_AUTH_TOKEN"]=="fixture" and env["REDIS_URL"]=="rediss://default:fixture@test-state:6379/0"
assert all(env[k]=="1" for k in ("REQUIRE_DASHBOARD_MFA","REQUIRE_TRANSFER_BUDGET","REQUIRE_MANAGED_STATE"))
assert env["EVIDENCE_VAULT_ENABLED"]=="0"
'
umask 077
temp=$(mktemp -d)
cleanup() {
    rm -f "$temp/server.key" "$temp/server.crt"
    rmdir "$temp"
    stack down -v
}
trap cleanup EXIT
(cd "$temp" && MSYS_NO_PATHCONV=1 openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=test-state -addext subjectAltName=DNS:test-state -keyout server.key -out server.crt 2>/dev/null)
tar -C "$temp" -cf - server.crt server.key | stack run --rm -T provision
stack up --build --wait --wait-timeout 120 --scale backend=2 backend
stack exec -T backend python - <<'PY'
import asyncio,os,ssl
from redis.exceptions import ConnectionError, AuthenticationError
from backend.app import state_machine, transfer_guard

async def test():
    url=os.environ["REDIS_URL"]
    async with state_machine.connect() as redis:
        assert await redis.ping()
        assert await transfer_guard.operate(redis,"status")=="paused"
    for wrong, error in [(url.replace("test-state","wrong-name"),ConnectionError),
                         (url.replace("fixture","invalid"),AuthenticationError)]:
        os.environ["REDIS_URL"]=wrong
        try:
            async with state_machine.connect() as redis:
                await asyncio.wait_for(redis.ping(),5)
        except error as exc:
            if error is ConnectionError and "hostname mismatch" not in str(exc).lower():
                raise
        except ssl.SSLCertVerificationError as exc:
            assert error is ConnectionError and "hostname mismatch" in str(exc).lower()
        else:
            raise AssertionError("Invalid managed state configuration accepted")
    print("PASS authenticated Redis TLS, rejected hostname mismatch and wrong password, transfers paused")
asyncio.run(test())
PY
check_replicas() {
    for replica in 1 2; do
        stack exec -T --index "$replica" backend python - "$1" <<'PY'
import httpx,sys,time
expected=int(sys.argv[1])
with httpx.Client(base_url="http://127.0.0.1:8000",trust_env=False,timeout=4) as client:
    assert client.get("/healthz").status_code==200
    for _ in range(10):
        result=client.get("/readyz")
        if result.status_code==expected:
            break
        time.sleep(.5)
    assert result.status_code==expected, result.status_code
    print("PASS liveness 200, readiness",expected)
PY
    done
}
check_replicas 200
stack stop test-state
check_replicas 503
stack start test-state
check_replicas 200
stack exec -T backend python -m backend.app.transfer_guard status | grep -qx paused
