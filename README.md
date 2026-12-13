# ScamShield

A Twilio ConversationRelay voice agent that screens inbound calls for a senior. Claude screens the caller and extracts evidence. Deterministic code and a Redis state machine decide everything else: risk bands, caregiver alerts, transfers and hangups. `IDEA.md` is the spec, and `CLAUDE.md` describes the architecture.

## Local setup

You need Python 3.11+, Node 22.12+ and Docker (for Redis). Commands are for PowerShell on Windows; on macOS or Linux use `.venv/bin/python`.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt   # pinned, reproducible
cd dashboard; npm ci; cd ..
Copy-Item .env.example .env        # then fill in real values; .env is gitignored
docker compose up -d redis         # Redis 7.4 on 127.0.0.1:6379
```

Check the install with:

```powershell
.venv\Scripts\python -m pytest -q          # backend, fakeredis, no network
cd dashboard; npm test; cd ..              # dashboard caregiver-action tests
```

## Run

Run each in its own terminal:

```powershell
.venv\Scripts\python -m uvicorn backend.app.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log
cd dashboard; npm run dev                  # http://localhost:3000, proxies /api to the backend
```

`GET http://127.0.0.1:8000/readyz` returns `{"status":"ready"}` once Redis is reachable. Sign in to the dashboard with `DASHBOARD_TOKEN`.

`--no-access-log` matters: uvicorn access logs are plain text and would record call SIDs from `/api/calls/{sid}`.

## Connect Twilio and Claude

1. Expose the backend over HTTPS: `ngrok http 8000`. Set `PUBLIC_BASE_URL` in `.env` to the `https://…` origin (no path), then restart uvicorn. Twilio signatures are checked against this exact origin.
2. In the Twilio console, on your number (`TWILIO_PHONE_NUMBER`):
   - **A call comes in**: webhook `POST {PUBLIC_BASE_URL}/twilio/voice`
   - **Call status changes**: `POST {PUBLIC_BASE_URL}/twilio/status`
   - **A message comes in**: webhook `POST {PUBLIC_BASE_URL}/twilio/sms`
3. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `CAREGIVER_PHONE_NUMBER` (the only phone allowed to send SMS commands), `SENIOR_PHONE_NUMBER` (transfer target), `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL`.
   - With a Twilio trial account, the caregiver and senior numbers must be verified caller IDs.

## Live test checklist

Watch the dashboard while you call `TWILIO_PHONE_NUMBER` from a phone that is not the caregiver's.

| Scenario | Say or do | Expected |
|---|---|---|
| Legitimate caller | "Hi, it's Dr. Lee's office confirming Tuesday's appointment." | Screener replies; risk stays low; Approve transfer → the senior's phone rings |
| Review band | "This is your bank, we need to verify a recent payment." | Clarifying reply; the caregiver gets one Review SMS with `HANGUP` and `APPROVE` commands |
| Scam caller | "Grandma, I'm in jail, I need gift cards now, read me the code on the back." | Fixed containment line; one Urgent SMS; the call ends after about 45 s unless Rose mode is started |
| SMS hangup | Reply `HANGUP <code>` from the caregiver phone | Call ends; the dashboard shows it closed |
| SMS transfer | Reply `APPROVE <code> <token>` during a review-band call (APPROVE tokens come only in the Review SMS) | The call is dialed through to the senior |
| Transfer failure | Restart uvicorn with a wrong `TWILIO_ACCOUNT_SID` (alert SMS fail too), then approve from the dashboard | Dashboard says the transfer failed and screening continues; the caller can keep talking |

Recording is off. Caller digits, emails and phone numbers are masked before they reach Claude, logs, SMS or the dashboard.
