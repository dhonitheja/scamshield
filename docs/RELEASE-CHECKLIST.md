# Release checklist (submission by Jan 23, 2027; hard deadline Jan 25, 2027 5 PM PT)

Tick each box in order. Steps marked 💲 spend money or contact real phones, so do them yourself.

## Code and gates
- [ ] `feat/scamshield-2.0` is merged to `main` through a reviewed PR, and CI is green on `main`.
- [ ] Locally: `ruff check .`, `ruff format --check .`, `mypy`, `pytest -q --cov` (gate 80%).
- [ ] Dashboard: `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`.
- [ ] `docker compose up --build` starts all three services, and `/readyz` returns `ready`.
- [ ] CHANGELOG "Unreleased" is moved to a version (for example `0.3.0`) and tagged.

## Deploy (see docs/DEPLOY.md)
- [ ] Run the production configuration check in the release image. Verify `/readyz` with private Redis and confirm unsigned Twilio webhooks receive HTTP 403.
- [ ] Disable demo routes in production. Run the judge sandbox only in a separate development deployment.
- [ ] Run the isolated two-worker test. Verify shared private Redis, disabled audio recording and proxy logging, and consent from all trial participants.
- [ ] Persistent TLS host is live, `PUBLIC_BASE_URL` matches it exactly, and `/readyz` is OK over HTTPS.
- [ ] 💲 Spend caps are set: Anthropic monthly spend limit, Twilio usage trigger, low balance with auto-recharge off.
- [ ] Twilio number webhooks are set: voice `/twilio/voice`, status `/twilio/status`, messaging `/twilio/sms`. Recording is off.
- [ ] `DASHBOARD_TOKEN` is long and random. `CAREGIVER_PHONE_NUMBER` and `SENIOR_PHONE_NUMBER` are set (verified caller IDs on a trial account).
- [ ] In the isolated demo only, restrict `SANDBOX_ALLOWLIST` to consenting test phones and set `SANDBOX_HOURLY_CAP`.

## Live proof (💲, real calls)
- [ ] On independent phones verify private warning audio, press 9, confirm senior disconnect before cleanup and confirm the caller hears the containment response. Check the signed callback and relay events in the deployment guide.
- [ ] Legitimate caller → low risk → dashboard approve → senior phone rings.
- [ ] Review band → clarifying line, liveness phrase, one Review SMS with `HANGUP` and `APPROVE`.
- [ ] Scam caller → containment line, one Urgent SMS, call ends within about 45 s, or 60 s with the containment agent on.
- [ ] Family claim → YES/IMPOSTOR SMS arrives. With a safe word set, the keypad challenge works.
- [ ] `HANGUP <code>` from the caregiver phone ends the call.
- [ ] Sandbox: request a call at `/demo` for each of the 3 scenarios. Warnings play, 9 ends the call, and the summary SMS arrives.
- [ ] Logs show no raw phone numbers, codes or caller text (search for `+1` and digit runs).

## Repo page
- [ ] README: sandbox link and dial-in number filled in (search for `fill in after deploy`).
- [ ] The LICENSE (MIT) shows at the top of the GitHub page, and the repo is public.
- [ ] The "Major updates built during the hackathon" section is current.
- [ ] No secrets in history (gitleaks runs in CI). Untracked local agent files are not committed.

## Open items (decide or drop before submission)
- [ ] Guardian Whisper bridge and coach leg: run the ADR-020 spike or take fallback A/B. Otherwise describe Whisper as policy only. Fallback B is built (senior text + dashboard Contain) if the spike fails.
- [x] Caller-name mismatch signal: built (FR-016.4), off unless `LOOKUP_ENABLED=1`.
- [x] Liveness is asked (and `CLARIFY` kept) in `AWAITING_APPROVAL` at Review risk (fixed, FR-017.1).
- [ ] After the hackathon: rotate all secrets, and turn the sandbox off.
