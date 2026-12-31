# Integrated caregiver authentication

This is an opt-in backend gateway for a single household. It supports existing username accounts with a permanent password and an enrolled authenticator app. Enrollment, password resets and account recovery must happen through a separate trusted provisioning process. The dashboard denies setup, SMS, password-only, remembered-device and other challenges. Never collect authenticator seeds in the dashboard.

## Deployment

1. Use an administrator-managed user pool with public sign-up disabled, MFA required, software TOTP enabled and no SMS or email fallback. Use a dedicated public client without a client secret, allow USER_PASSWORD_AUTH, enable token revocation and prevent user existence errors. Keep device remembering off. Use a private synthetic account for initial validation.
2. Assign each approved user to the exact group `<HOUSEHOLD_ID>-caregivers`. Use a dedicated runtime role granting only `cognito-idp:DescribeUserPoolClient` and `cognito-idp:AdminListGroupsForUser` on that pool. Use workload credentials. Never give this role group management permissions.
3. Set backend `COGNITO_ENABLED=1`, `REQUIRE_DASHBOARD_MFA=1`, `HOUSEHOLD_ID`, `COGNITO_POOL_ID`, `COGNITO_CLIENT_ID`, and `DASHBOARD_ORIGIN` (exact lowercase HTTPS origin without a trailing slash). Store an independent Fernet key in the secret manager as `COGNITO_SESSION_KEY`. Generate it with Fernet.generate_key() in a trusted provisioning system. Share only among replicas of this household. Rotate it to invalidate local sessions. Remove external gateway secrets and bearer tokens. Never restore old Redis sessions.
4. Build the dashboard with `NEXT_PUBLIC_COGNITO_ENABLED=1`. Compose reads `COGNITO_ENABLED=1` from the build shell for this argument. A backend env file alone does not change the browser build. Only the switch is public. Rebuild and deploy the matching frontend and backend together.
5. Serve dashboard and API on one HTTPS origin with a dedicated hostname. Restrict backend ingress. Preserve Origin, Sec-Fetch-Site, X-ScamShield-Request and Set-Cookie. Disable caching, streaming buffers, cross-origin access, request body logging, SDK debug logging and cookie logging. Rate limit login at the trusted edge across replicas. Allow outbound HTTPS to the configured AWS region and use private authenticated TLS Redis 6.2+ with GETDEL. Keep transfers paused.

## Session behavior

The gateway checks the client and requires an explicit SOFTWARE_TOKEN_MFA challenge. A single-use challenge lasts two minutes. Restart login after a bad code. Cookies are opaque, Secure, HttpOnly, SameSite Strict and host-only. Redis holds encrypted records scoped to the client, pool, household and origin. The gateway discards refresh and ID tokens. A session lasts at most 15 minutes, bounded by the access token lifetime.

Each protected request checks Cognito GetUser and current group membership. The stream closes within a 15-second authorization interval under normal operation. Reconnect requires fresh authorization. Sign out consumes the Redis session before GlobalSignOut, which affects the user across devices. A provider outage can prevent global revocation. If sign-out is unconfirmed, remove group membership, issue an administrator global sign-out and confirm denial on every device before restoring access. A Redis outage can also prevent local deletion. Keep ingress closed during recovery.

After a valid same-origin sign-out request reaches the gateway, it expires both browser cookies even when a session has expired or a dependency is unavailable. A 401 or 503 means the gateway could not confirm sign-out. Clearing browser cookies alone cannot invalidate a copied session during a Redis outage. Follow the recovery procedure above. Requests rejected at the origin boundary cannot clear cookies.

Duplicate login or MFA fields are rejected. Membership checks have a ten-second deadline. A repeated pagination token or timeout denies the current request without treating a temporary provider failure as proof of lost membership.

## Offline checks

Install the constrained development dependencies. Run `python -m pytest tests/test_cognito.py`. Run `npm test` in dashboard with the build switch unset. Build there with `NEXT_PUBLIC_COGNITO_ENABLED=1`, default localhost backend and telemetry disabled. From the repository root run `python -m pytest tests/cognito_proxy_drill.py` with loopback ports 8000 and 34187 free. The drill uses a synthetic HTTP client behind a simulated TLS boundary, real Next.js and FastAPI, fake Redis and stubbed AWS SDK responses. It manually forwards Secure cookies on loopback. Never run it against a deployed target.

Before rollout repeat the authorization matrix in STAGING-VALIDATION.md with real TLS, a browser, two devices, a dedicated pool, actual IAM and managed Redis. Confirm revocation latency and provider quotas under load. Roll back by closing ingress, invalidating sessions and restoring a matching previously approved gateway and frontend. Never disable mandatory MFA to restore availability.
