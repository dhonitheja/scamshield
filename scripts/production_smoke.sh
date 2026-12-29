#!/bin/sh
set -eu
export COMPOSE_DISABLE_ENV_FILE=1
stack() {
    docker compose -p "shield-smoke-$$" -f compose.yaml -f compose.production.yaml -f compose.production-test.yaml "$@"
}
stack config --format json | python -c '
import json, sys
c = json.load(sys.stdin)
assert all(n.get("internal") for n in c["networks"].values())
assert all(not s.get("ports") for s in c["services"].values())
assert c["services"]["backend"]["environment"]["TWILIO_AUTH_TOKEN"] == "fixture"
'
trap 'stack down -v' EXIT
stack up --build --wait --wait-timeout 120
stack exec -T backend python - <<'PY'
import asyncio, os, time
import httpx, jwt
from backend.app import transfer_guard, ai_guard
from backend.app.state_machine import connect
from backend.app.classifier import Classification, POLICY_VERSION

assert os.environ["TWILIO_AUTH_TOKEN"] == "fixture"
async def drill():
    r = connect()
    assert await transfer_guard.operate(r, "status") == "paused"
    async def offline(*args):
        raise TimeoutError
    async def healthy(*args):
        await asyncio.sleep(.25)
        return Classification(turn_id=1,policy_version=POLICY_VERSION,signals=[],uncertainty_note="")
    try:
        for _ in range(3):
            try:
                await ai_guard.classify(r,offline,1,{1:"fixture"})
            except ai_guard.Unavailable:
                pass
        assert await r.exists(ai_guard.OPEN)
        await asyncio.sleep(ai_guard.COOLDOWN+1)
        replies=await asyncio.gather(*(ai_guard.classify(r,healthy,1,{1:"fixture"}) for _ in range(8)),return_exceptions=True)
        assert sum(isinstance(x,Classification) for x in replies)==1
        assert sum(isinstance(x,ai_guard.Unavailable) for x in replies)==7
        assert not await r.exists(ai_guard.OPEN)
        assert await transfer_guard.operate(r,"status")=="paused"
    finally:
        await r.aclose()
asyncio.run(drill())
headers={"Authorization":"Bearer "+os.environ["DASHBOARD_TOKEN"]}
url="http://dashboard:3000/api/operations"
assert httpx.get(url,headers=headers,trust_env=False).status_code==401
for household, expected in [("other",401),("offline",200)]:
    now=int(time.time())
    claims=dict(sub="fixture",iss="scamshield-gateway",aud=household,iat=now,exp=now+60,amr=["mfa"],role="caregiver")
    headers["x-scamshield-identity"]=jwt.encode(claims,os.environ["GATEWAY_SIGNING_SECRET"],algorithm="HS256")
    reply=httpx.get(url,headers=headers,trust_env=False)
    assert reply.status_code==expected, reply.status_code
    if expected==200:
        assert reply.json()["control"]=="paused"
print("PASS isolated recovery probe, pause preserved, household and MFA enforcement")
PY
stack restart redis
stack up -d --wait --wait-timeout 90
stack exec -T backend python -m backend.app.transfer_guard status | grep -qx paused
stack exec -T dashboard node -e '
const urls = ["http://backend:8000/readyz", "http://backend:8000/docs", "http://127.0.0.1:3000/api/events"];
Promise.all(urls.map(async url => (await fetch(url, {signal: AbortSignal.timeout(4000)})).status))
  .then(status => {console.log(status); process.exit(status.join() === "200,404,401" ? 0 : 1)});
'
