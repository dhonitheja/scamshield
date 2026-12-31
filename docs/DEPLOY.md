# Deploying ScamShield

ScamShield needs a **persistent public HTTPS origin**. Twilio signs every webhook and the ConversationRelay WebSocket upgrade against `PUBLIC_BASE_URL`, so the origin must not change between restarts. Use a real host with your own domain, not an ngrok tunnel.

## What the host must provide

- **TLS on a stable domain** for both HTTPS (`/twilio/*`, `/api/*`, `/demo`, `/sandbox/*`) and WSS (`/ws/relay`, `/ws/sandbox`).
- **Long-lived WebSockets.** A call can last several minutes. Set proxy idle timeouts to at least 5 minutes.
- **Path, query and `X-Twilio-Signature` passed through unchanged.** The app ignores forwarded host headers on purpose, and it rebuilds the signed URL from `PUBLIC_BASE_URL`.
- **The real client address must reach the rate limiter.**
  - Behind a proxy, every request appears to come from the proxy, so each limit would become one shared bucket. Anyone could use it up and lock out real Twilio webhooks.
  - Set `SCAMSHIELD_TRUSTED_PROXIES` in the Compose shell to the verified proxy peer addresses as seen by Uvicorn. The production overlay defaults to loopback. Verify the Docker gateway address before trusting it. Wildcard trust is rejected in production.
  - The proxy must overwrite `X-Forwarded-For`, not pass a client's own value through. Caddy's `reverse_proxy` ignores incoming `X-Forwarded-*` values by default "to prevent spoofing" (https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).
  - This affects only the limiter. Signatures still use `PUBLIC_BASE_URL`.
- **One backend instance**, or several that share one Redis. All call state lives in Redis. The rate limiter is per process, so its limits multiply with the instance count.
- **Redis 7.x** with Streams and `GETDEL`, private to the backend, with persistence off (call state is short-lived and redacted).

## Production checks

Direct production launches must explicitly set `REQUIRE_DASHBOARD_MFA=1` and `REQUIRE_TRANSFER_BUDGET=1`. The production Compose overlays already supply these flags. Set the independent gateway secret, household, and positive budget and reserve values before preflight. Wildcard and all-address proxy ranges are rejected. Use only specific proxy addresses or narrowly scoped CIDRs.

Set `REDIS_URL` explicitly. The private Compose service at `redis://redis:6379/0` is the only plaintext exception. Keep that hostname exclusive to the isolated state network. Every other production endpoint requires authenticated TLS, including when `REQUIRE_MANAGED_STATE` is unset. The managed overlay also rejects the plaintext exception.

Set `SCAMSHIELD_ENV=production` in the deployed environment. Development remains the default. Startup rejects missing or example credentials, a short dashboard token, invalid or overlapping destinations, and active demo routes. Use a unique random dashboard token of at least 32 characters. Keep the judge sandbox in a separate development deployment.

Run the following before routing calls. The configuration check uses the container environment and prints no credential values. It cannot check model access, carrier routing, consent, billing limits or the reachability of a public host.

```sh
docker compose -f compose.yaml -f compose.production.yaml build
docker compose -f compose.yaml -f compose.production.yaml run --rm --no-deps backend python -c "from backend.app.config import validate_startup; validate_startup()"
```

For the baseline deployment leave `WHISPER_BRIDGE=0`, `SENIOR_MEDIA_BRIDGE=0`, `EVIDENCE_VAULT_ENABLED=0` and `VAULT_CAPTURE_APPROVED=0`. Keep the synthetic vault lab separate.

Use Compose 2.24.4 or newer for the override tags. Create a private `.env.production` from the example before preflight and restrict it to the deployment account. The production overlay isolates Redis, disables evidence capture, drops capabilities, uses read-only filesystems and waits for readiness. It requires a configured coach destination when Whisper is enabled. Check DNS and TLS independently. Host syntax checks do not resolve DNS.

Run `sh scripts/production_smoke.sh` from the repository root on Linux with Docker Compose and Python. It replaces credentials with fixtures, removes published ports, checks network isolation, verifies readiness and unauthenticated dashboard rejection, then removes its disposable stack. Never deploy the test overlay.

### Multiple hosts

Run `sh scripts/managed_state_smoke.sh` with Docker Compose, Python, tar and OpenSSL. It uses two isolated backend replicas and disposable TLS Redis. It checks the trusted connection, wrong hostname, invalid password, readiness during Redis loss, and recovery with transfers paused. It removes its temporary certificate, volumes and network at exit. Bind no host ports. This drill simulates dependency loss on one host. Actual managed-service promotion and zone failure require a separate staging test.

For separately scheduled hosts behind a health-checking ingress, append `-f compose.managed-state.yaml` after `-f compose.production.yaml` on every host. This removes the bundled Redis dependency. Set `REDIS_URL` in the private production environment file to a dedicated authenticated `rediss://` endpoint with a trusted certificate, a stable primary endpoint and no URI query parameters. Do not publish the rendered configuration. Use a single writable primary with automatic failover and no sharding. Room and call keys are read together. Redis Cluster cross-slot operations are unsupported.

Provision the managed service outside Compose. Verify TLS identity, network restrictions, Pub/Sub, no eviction, disabled command argument logs and transient data retention. Route new connections only to ready backends. Drain existing sockets before replacing an instance. The overlay provides configuration only. Test failover, stale replicas, operator pauses and multi-zone routing in staging before enabling traffic. See [release and recovery](PRODUCTION-RECOVERY.md).

### Production identity and household boundary

The production overlay requires MFA and an admission budget. Use one backend deployment, private Redis, Twilio routing configuration and independent secrets per household. Never share a Redis database across households. Set `HOUSEHOLD_ID` to a non-personal identifier.

For the integrated Cognito gateway follow [Cognito deployment and offline tests](COGNITO.md). This mode rejects bearer tokens and external identity headers. The following external gateway instructions apply only when `COGNITO_ENABLED=0`. For that mode provision an independent random `GATEWAY_SIGNING_SECRET` of at least 32 bytes in the identity gateway and backend only. Keep the separate caregiver bearer token. Neither secret belongs in client-side code.

Place a trusted sign-in gateway in front of the dashboard including every `/api/` path. Require MFA, caregiver membership and a current session. Strip incoming `X-ScamShield-Identity` and issue a fresh HS256 assertion in that header on each authenticated upstream request. The gateway must set `iss=scamshield-gateway`, a nonempty subject, a single audience equal to this household, `role=caregiver`, an `amr` array containing `mfa` only after successful MFA, and integer `iat` and `exp` at most 300 seconds apart. Synchronize clocks. The backend stops sending events after expiration. Configure the gateway to deny unauthenticated requests and never log tokens, cookies, transcripts or query strings. Keep the app ports private. The sample reverse proxy alone cannot issue assertions.

### Capacity and cost protection

Set `MAX_ACTIVE_TRANSFERS` per deployment. This limits reserved transfers, not inbound screening or concurrent AI requests. The default is five. A terminal caller status frees its slot. Missing callbacks and unconfirmed transfers retain a conservative 65-minute reservation. Confirm the one-hour maximum leg duration with the carrier. Dashboard status polls every 15 seconds and shows the shared limits, AI restriction and any detected coach loss in the previous 15 minutes. A recent loss alert may persist after a call ends.

Set positive integer `TRANSFER_BUDGET_CENTS` and `TRANSFER_RESERVE_CENTS` in production using reviewed pricing and maximum duration. Each admitted attempt reserves the configured estimate until midnight UTC even if dispatch fails. Use the provider's billing controls and usage alerts independently. Screening, international fees, SMS and model usage are not metered by this counter. Redis data loss clears reservations and the manual permit. Reconcile actual spending, open calls and the remaining allowance before reopening. If uncertain, remain paused until reconciliation or the next accounting day.

### Emergency transfer pause

Production requires a shared Redis permit for new transfers. It starts paused with empty Redis. Development skips this guard unless `TRANSFER_GUARD=1`. Deploy all workers together before relying on the guard. Do not mix versions. Restrict shell access to authorized operators and retain operator audit logs. There is no public control endpoint.

Run these commands on the production host. The first pauses new transfers. The second must report `paused`.

```sh
docker compose -f compose.yaml -f compose.production.yaml exec -T backend python -m backend.app.transfer_guard pause
docker compose -f compose.yaml -f compose.production.yaml exec -T backend python -m backend.app.transfer_guard status
```

If status cannot be confirmed, stop new inbound routing at the provider and check active calls there. Pause blocks new approvals, transfer dispatch and pending outbound legs at their next check. It cannot recall a provider request already dispatched or terminate an active conversation. If a senior may be exposed, use containment or hangup and independently confirm both leg outcomes. Watch for `transfer_blocked` and `coach_skipped`. Existing warnings, hangup, alerts and keypad containment remain available while their dependencies are healthy.

After resolving the incident, reconcile active calls, verify Redis health and run isolated checks. Only an authorized operator should run the status command with `enable` in place of `status` to reopen transfers. Verify status and obtain fresh approvals. Re-enabling never revives approvals issued before a pause. Record who changed the state, why and when. A backend restart retains the Redis decision. Loss of the permit requires deliberate reactivation.

`TRANSFER_LIMIT_PER_MINUTE` defaults to five attempts per rolling minute across the shared Redis deployment. Failed dispatches consume budget. Pause and resume preserve the counter. This is neither a billing cap nor a concurrency limit. The guard covers caregiver transfers and their conference legs. It does not stop inbound calls, SMS, or the separate development sandbox.

### AI outage response

Production always protects both screening and coach classification. Set `AI_GUARD=1` for development testing with mocked providers. Each turn allows six seconds for the primary classifier and, if configured, three seconds for an approved alternative on the same Anthropic account. Leave `ANTHROPIC_BACKUP_CLASSIFIER_MODEL` empty until evaluated. Enabling it can incur additional costs and cannot bypass account-wide outages. Streaming conversational replies retain the existing fixed fallback.

An exhausted assessment leaves the screening turn unapproved. The coach sends a fixed localized outage message once per active coach connection. A fixed caregiver SMS is attempted at most once per five minutes across this Redis deployment. Monitor `ai_notice_failed` independently because the phone provider or Redis may also be unavailable.

Three exhausted assessments within the 60-second window starting at the first failure block new transfers across workers. The operator status shows `restricted-ai` if the manual permit is present. After 30 seconds, one new assessment may probe recovery. Only a verified response closes the circuit. A failed or cancelled probe leaves the block in place until another probe succeeds. An operator pause remains in force across recovery. Request new approvals after an outage.

On `ai_circuit_open`, check active seniors first, pause transfers if necessary, inspect provider status, quota and model access, and check Redis. Monitor `ai_backup_used` for persistent primary failures. Confirm `ai_circuit_recovered` and operator status before reopening manually. Never clear the circuit keys to force recovery. This controls admission, not provider requests already in flight.

### Voice languages

Set the household's preferred language before starting the backend. For a Telugu-speaking senior with an English greeting and multilingual caller screening, use

```dotenv
SENIOR_LANGUAGE=te
VOICE_LANGUAGE=en
VOICE_AUTO_DETECT=1
```

Both language settings accept `te` (Telugu), `hi` (Hindi), `es` (Spanish) or `en` (English). Restart the backend after changing them. The senior setting selects fixed Guardian Whisper warnings and optional fallback transfer texts. It never follows the caller. One deployment currently serves one household. Live conversation audio between the two people passes through unchanged.

With detection off, screening stays in the configured greeting language. With detection on, final speech turns can switch screening between supported languages. Missing or unsupported tags retain the last selection. After a handoff, the screening session restores that selection from call state. The English-only default preserves the existing provider configuration.

Automatic mode uses Deepgram transcription and Google speech synthesis through Twilio. Review provider access, privacy terms and costs before enabling. Test each language with native speakers, including accents, mixed-language scams, digit masking, warning audibility and keypad exit. Spoken digit matching covers common individual digit words, not every numeric expression. Caller-name lookup still parses English introductions only. Dashboard and caregiver messages remain in English.

### Offline media test

From the repository root, run the worker checks and load test. Always run the last command for cleanup, including after a failure.

```sh
docker compose -f compose.media-test.yaml run --build --rm -T check
docker compose -f compose.media-test.yaml run --rm -T check python -m media_load --calls 10 --seconds 8
docker compose -f compose.media-test.yaml down
```

The test uses two separate Uvicorn processes, synthetic signed requests and a disposable Redis on a Docker internal network. No host ports, application credentials or phone numbers are needed. Image downloads and builds may require internet access. The test checks audio delivery in both directions, concurrent room isolation, duplicate rejection, keypad authorization, a single-use containment callback and cleanup after killing a worker. It cannot establish what a human listener heard.

### Interpreting the load test

Use 2–60 calls and 4–60 seconds. Each pair of workers handles up to 30 rooms. Each direction sends a tagged 160-byte frame every 20 ms without waiting for delivery. Half the calls press 9 midway through the run, while the others continue. The test checks frame order and contents, containment on the senior's 9, caller handoff, rejection of late prompts and cleanup. The classifier waits 100 ms and returns a fixed signal.

The report shows median, p95, p99 and maximum times. Audio timing starts at actual send. Pacing measures how late the simulator sent each frame. Exit and handoff both start at the senior's 9. The handoff ends when the caller relay receives the containment text.

One local run with `--calls 60 --seconds 20` on four workers delivered all 90,000 frames. Audio p95 was 156 ms and p99 was 330 ms. Handoff p95 was 490 ms. The generator shared the host and missed its send schedule by 82 ms at p95. Before setting a production capacity limit, repeat with an independent load generator on representative infrastructure. These timings exclude carrier, speech recognition, real classification and playback delays.

### Supervised media trial

Set `WEB_CONCURRENCY` to a positive integer, for example `2`. All workers and replicas must use the same private Redis service, database, public origin, authentication settings and bridge flags. The two WebSockets can land on different workers without sticky sessions. Drain existing calls before switching from the old process-local version. Losing a worker ends affected audio sessions. It cannot migrate an open WebSocket.

Redis now handles live audio via Pub/Sub. Use a dedicated Redis instance with restricted clients, TLS across hosts and credentials supplied by a secret manager. Allow the backend to subscribe and publish on `guardian:audio:*` and to manage its short-lived keys. Disable command capture, including Redis slow logging of payloads, and never use MONITOR on live traffic. Logical Redis databases alone do not isolate Pub/Sub. Budget one additional subscriber connection per active media socket. Monitor connection limits, network latency and worker restarts without logging audio or ticket values.

Forward signed POST requests to `/twilio/conference-exit` and WebSocket upgrades to `/ws/senior-media` without changing the path or query. Disable proxy access logs and request capture. See [ADR-027](design/adrs/ADR-027-whisper-bridge.md) for flags and consent requirements.

When the senior presses 9, the relay stops forwarding audio. The worker checks the room assignment and phone lease in the same Redis transaction that locks the call in containment and grants a single-use exit callback for 60 seconds. The worker then closes the phone socket. A replaced worker or reassigned room cannot grant the callback. A missing or expired grant causes the callback to hang up. Verify the caller's actual response during an authorized pilot. The callback can arrive before the dashboard update, so correlate events by call reference instead of assuming a fixed log order.

On 9, check for `senior_keypad_received`, `containment_requested`, `containment_callback`, `containment_relay_attached` and `containment_opening_sent`. Confirm the senior disconnected before cleanup and the caller heard the neutral response. A risk lock alone cannot verify this. If either check fails, stop new trial calls, end or drain existing calls, disable both bridge flags, recreate the backend and verify direct transfer in staging before resuming service.

## Simplest setup: one VM

1. Get a small Linux VM and a DNS name pointing at it, such as `scamshield.example.com`.
2. Install Docker, clone the repo, configure `.env.production` and complete the production checks above.
3. Run `docker compose -f compose.yaml -f compose.production.yaml up -d --build --wait`. Backend and dashboard bind to `127.0.0.1` only.
4. Put a TLS reverse proxy in front. [Caddy](https://caddyserver.com/docs/automatic-https) gets and renews certificates by itself:

   ```text
   scamshield.example.com {
       reverse_proxy /twilio/* 127.0.0.1:8000
       reverse_proxy /ws/*     127.0.0.1:8000
       reverse_proxy /readyz   127.0.0.1:8000
       reverse_proxy *         127.0.0.1:3000
   }
   ```

   The dashboard on port 3000 proxies `/api/*` to the backend itself. Its traffic needs `DASHBOARD_TOKEN`, so make that a long random value.
5. Open only ports 80 and 443. Check `https://scamshield.example.com/readyz`.
6. In the Twilio console, point the number's voice, status and messaging webhooks at the paths listed in the README.

A managed platform (any host that runs a Docker image with TLS and WebSockets) works too. Run the backend from the root `Dockerfile` (it honours `PORT`), and the dashboard from `dashboard/Dockerfile` with the build arg `BACKEND_ORIGIN` set to the backend's internal URL.

## Before going live: spend caps

Real calls and SMS cost money on Twilio, and each caller turn makes up to two Claude requests. Set limits first:

- **Anthropic:** in the Claude Console, under **Spend limits**, set a **Monthly spend limit** (https://platform.claude.com/spending/spend-limits). Once the limit is reached, requests return HTTP 400 `invalid_request_error`. ScamShield then falls back to fixed lines: assessment failure gives `FALLBACK`, and transfer stays blocked for that turn. Workspaces can have their own spend and rate limits. Source: https://platform.claude.com/docs/en/api/rate-limits
- **Twilio:** create **Usage Triggers** (for example on `totalprice`, `TriggerBy=price`, `Recurring=daily`). A trigger is a webhook that "notifies your application of usage thresholds". It is checked about once a minute and does **not** stop usage on its own, so point it at an alert you will see. Source: https://www.twilio.com/docs/usage/api/usage-trigger. Keep the account balance low, and leave auto-recharge off during the hackathon.
- **ScamShield's own caps:** `SANDBOX_HOURLY_CAP` (default 10 outbound demo calls per hour), one sandbox call per number per hour, a 180 s sandbox call limit, a 60 s containment cap, per-client rate limits, and `LOOKUP_ENABLED` off unless you want paid Lookup queries.

## Secrets

- Secrets live only in the host's environment or in `.env`, which is gitignored. Never put them in the image, compose file or logs.
- Rotate `TWILIO_AUTH_TOKEN`, `ANTHROPIC_API_KEY` and `DASHBOARD_TOKEN` after the demo period.
- Keep call recording off on the Twilio number.
