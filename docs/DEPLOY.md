# Deploying ScamShield

ScamShield needs a **persistent public HTTPS origin**. Twilio signs every webhook and the ConversationRelay WebSocket upgrade against `PUBLIC_BASE_URL`, so the origin must not change between restarts. Use a real host with your own domain, not an ngrok tunnel.

## What the host must provide

- **TLS on a stable domain** for both HTTPS (`/twilio/*`, `/api/*`, `/demo`, `/sandbox/*`) and WSS (`/ws/relay`, `/ws/sandbox`).
- **Long-lived WebSockets.** A call can last several minutes. Set proxy idle timeouts to at least 5 minutes.
- **Path, query and `X-Twilio-Signature` passed through unchanged.** The app ignores forwarded host headers on purpose, and it rebuilds the signed URL from `PUBLIC_BASE_URL`.
- **The real client address must reach the rate limiter.**
  - Behind a proxy, every request appears to come from the proxy, so each limit would become one shared bucket. Anyone could use it up and lock out real Twilio webhooks.
  - So set uvicorn's `FORWARDED_ALLOW_IPS` to the proxy's address. `compose.yaml` sets `*`, which is safe only because the port is published on host loopback. Never expose the backend port publicly with that setting.
  - The proxy must overwrite `X-Forwarded-For`, not pass a client's own value through. Caddy's `reverse_proxy` ignores incoming `X-Forwarded-*` values by default "to prevent spoofing" (https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).
  - This affects only the limiter. Signatures still use `PUBLIC_BASE_URL`.
- **One backend instance**, or several that share one Redis. All call state lives in Redis. The rate limiter is per process, so its limits multiply with the instance count.
- **Redis 7.x** with Streams and `GETDEL`, private to the backend, with persistence off (call state is short-lived and redacted).

## Production checks

Set `SCAMSHIELD_ENV=production` in the deployed environment. Development remains the default. Startup rejects missing or example credentials, a short dashboard token, invalid or overlapping destinations, and active demo routes. Use a unique random dashboard token of at least 32 characters. Keep the judge sandbox in a separate development deployment.

Run the following before routing calls. The configuration check uses the container environment and prints no credential values. It cannot check model access, carrier routing, consent, billing limits or the reachability of a public host.

```sh
docker compose build backend
docker compose run --rm --no-deps -e SCAMSHIELD_ENV=production backend python -c "from backend.app.config import validate_startup; validate_startup()"
```

For the baseline deployment leave `WHISPER_BRIDGE=0`, `SENIOR_MEDIA_BRIDGE=0`, `EVIDENCE_VAULT_ENABLED=0` and `VAULT_CAPTURE_APPROVED=0`. Keep the synthetic vault lab separate.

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

On 9, check for `senior_keypad_received`, `containment_requested`, `containment_callback`, `containment_relay_attached` and `containment_opening_sent`. Confirm the senior disconnected before cleanup and the caller heard the neutral response. A risk lock alone cannot verify this. If either check fails, stop new trial calls, end or drain existing calls, disable both bridge flags, recreate the backend and verify direct transfer in staging before resuming service.

## Simplest setup: one VM

1. Get a small Linux VM and a DNS name pointing at it, such as `scamshield.example.com`.
2. Install Docker, clone the repo, and create `.env` from `.env.example` with `PUBLIC_BASE_URL=https://scamshield.example.com`.
3. Run `docker compose up -d --build`. Backend and dashboard bind to `127.0.0.1` only.
4. Put a TLS reverse proxy in front. [Caddy](https://caddyserver.com/docs/automatic-https) gets and renews certificates by itself:

   ```text
   scamshield.example.com {
       reverse_proxy /twilio/* 127.0.0.1:8000
       reverse_proxy /ws/*     127.0.0.1:8000
       reverse_proxy /sandbox/* 127.0.0.1:8000
       reverse_proxy /demo     127.0.0.1:8000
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
