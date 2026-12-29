#!/bin/sh
# Local staging only. Do not inherit .env or accept a project name or image from the shell.
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
unset SCAMSHIELD_TRUSTED_PROXIES
stack() {
    docker compose -p scamshield-staging -f compose.yaml -f compose.production.yaml -f compose.production-test.yaml "$@"
}
stack config --format json | python -c '
import json,sys
c=json.load(sys.stdin)
assert set(c["services"])=={"redis","backend","dashboard"}
assert all(v.get("internal") for v in c["networks"].values())
for s in c["services"].values():
    assert not s.get("ports") and not s.get("network_mode") and not s.get("volumes")
e=c["services"]["backend"]["environment"]
assert e["SCAMSHIELD_ENV"]=="production"
assert e["PUBLIC_BASE_URL"]=="https://voice.example.org"
assert e["TWILIO_AUTH_TOKEN"]==e["ANTHROPIC_API_KEY"]=="fixture"
assert e["EVIDENCE_VAULT_ENABLED"]==e["VAULT_CAPTURE_APPROVED"]=="0"
assert e["REQUIRE_DASHBOARD_MFA"]==e["REQUIRE_TRANSFER_BUDGET"]=="1"
assert e["REDIS_URL"]=="redis://redis:6379/0"
'
check() {
    for i in 1 2; do
        stack exec -T --index "$i" backend python - <<'PY'
import asyncio,httpx
from backend.app import state_machine,transfer_guard
async def verify():
    async with state_machine.connect() as redis:
        assert await transfer_guard.operate(redis,"status")=="paused"
        assert not await redis.exists(transfer_guard.SLOTS)
asyncio.run(verify())
assert httpx.get("http://127.0.0.1:8000/readyz",trust_env=False).status_code==200
assert httpx.get("http://dashboard:3000/api/operations",trust_env=False).status_code==401
print("PASS ready, no transfer reservations, transfers paused, dashboard requires authentication")
PY
    done
}
case "${1:-status}" in
    up) stack up --build --wait --wait-timeout 150 --scale backend=2
        stack exec -T backend python -m backend.app.transfer_guard pause
        check ;;
    status) stack ps; check ;;
    down) stack down ;;
    *) echo 'Usage: sh scripts/staging.sh [up|status|down]' >&2; exit 2 ;;
esac
