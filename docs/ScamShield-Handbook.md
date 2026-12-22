# ScamShield 2.0

## Product, engineering and operations handbook

A convincing caller can get past a familiar phone number, a calm voice and a plausible story. ScamShield screens calls to a designated Twilio number before a senior’s phone rings. A caregiver reviews the evidence and decides whether to let the caller through.

> The central safeguard is a decision made outside the caller’s conversation. The caller cannot talk the AI into granting a transfer. Even a low-risk call needs caregiver approval.

## What has been demonstrated

The local system can screen synthetic conversations, enforce transfer policy, issue a warning over a simulated voice connection, process a keypad event and seal an incident for independent verification. The evidence vault runs in a separate lab.

In one supervised two-device trial only the senior heard the warning. The senior pressed 9 and disconnected. The backend locked the call in containment, but the caller redirect failed. The revised signed conference exit callback has passed offline tests only. Use direct transfer outside supervised trials. See [deployment guidance](DEPLOY.md) and [ADR-027](design/adrs/ADR-027-whisper-bridge.md).

## How to use this handbook
|Reader|Start here|
|---|---|
|Families and product teams|Pages 2–4 explain the problem, a worked call and caregiver actions.|
|Engineers|Pages 5–10 cover architecture, scoring, authorization, voice routing and evidence.|
|Operators|Pages 11–14 cover prerequisites, local setup, Twilio and the vault lab.|
|Reviewers and maintainers|Pages 15–20 cover interfaces, engineering problems, tests, recovery and launch decisions.|

## Scope of this edition

This handbook reflects the local working tree based on fc4bb32, including uncommitted vault and call-safety changes. The validation snapshot is from 20 December 2026. It describes a tested prototype. It makes no certification or fraud-prevention guarantee.

# 02. The problem and the people involved

## Why a number blocklist leaves a gap

A caller posing as a bank employee can ask for a one-time code before a family member notices. Another caller may claim to be a grandchild, describe an emergency and demand secrecy. The dangerous behavior is often the request itself. The same telephone number can carry routine and risky conversations.

The project focuses on buying time, making the request visible to a trusted person and keeping the caller from controlling the decision. It also preserves selected evidence so someone can later check whether an exported record changed.
|Person|What can go wrong|What ScamShield provides|
|---|---|---|
|Senior|Pressure to act before checking the story.|Screening before a transfer, optional safety reminders and an exit path.|
|Caregiver|A vague warning gives too little context to decide.|Risk changes, matching caller quotes, a dashboard and limited SMS commands.|
|Legitimate caller|An urgent but genuine request may sound suspicious.|Clarifying questions and human review when the policy allows transfer.|
|Incident reviewer|A screenshot or copied excerpt may change after the call.|An optional signed record with an independently checkable event sequence.|

## What must be true

Calls must reach the configured Twilio number. Calls placed directly to the senior’s personal number bypass this application. A caregiver needs an available, independent channel. A working phone service, speech connection and application host are essential.

## What the application cannot decide

A matching name, a passed challenge or a low score cannot establish identity. A high score can be wrong. The application has no acoustic voice-clone detector, does not reverse payments, and cannot guarantee that an alert arrives. A family needs a separate plan for urgent legitimate calls when a caregiver is unavailable.

# 03. A bank impersonation call, step by step

## Worked example

A caller says, “I’m with the bank’s fraud department. Someone is draining your account. Act now. Read me the code. Don’t tell anyone.” The following scores illustrate one possible classification. The example assumes no telephone or identity adjustments.
|Step|Evidence accepted by the application|Score and consequence|
|---|---|---|
|1|The caller claims official authority. The classifier identifies a supporting phrase.|25. Screening continues. The senior’s phone has not rung.|
|2|“Act now” supports urgency.|40. Review begins. A caregiver alert may offer approval and hangup commands.|
|3|“Read me the code” supports a credential request.|65. The new evidence invalidates the old approval. The caregiver should reassess.|
|4|“Don’t tell anyone” supports secrecy.|85. The call enters containment. A transfer is no longer allowed.|

## Why the order matters

If an alert issued at 40 still sits on the caregiver’s phone when the call reaches 85, its old approval must fail. The backend checks the current call state and credential again. An old text message cannot override the later risk decision.

## If the request starts after transfer

The caller might wait until a caregiver approves the call before asking for a code. In conference mode the coach can request a fixed warning. In direct transfer mode, there is no ongoing speech monitor. The dashboard’s Contain action is the caregiver’s fallback during a transferred call.

## What evidence can show

A signed record can show that a category, score transition or intervention request was recorded. A valid signature cannot establish that the caller was a fraudster, the transcription was perfect, or the senior actually heard a warning.

> The synthetic vault demonstration uses a separate, shorter incident. Its four events should not be mistaken for a recording of this example.

# 04. Caregiver and senior operating guide

## Before a call

Agree on a trusted way to call each other back. Use a contact already known to the family. Explain why a call may pause for review. If using a safe word, set a private 6–12 digit value through the authenticated dashboard and keep it out of messages and transcripts.

## When the dashboard shows an active call

1. Check that the connection indicator says Live. Select the correct call. Read the quoted request and compare current risk with peak risk.

2. Verify the story using an independent contact. For example, contact the family member through a saved number. An inbound identity claim alone is insufficient.

3. Choose Approve transfer only when you are satisfied and the control is available. Choose Hang up to end a suspicious call. A disabled button can reflect stale state or an unavailable action.

4. If a transferred call becomes suspicious, select Contain. If the phone service does not confirm the redirect, use Hang up and check directly with the senior.

## Responding by SMS

Use the exact command supplied in the current alert. The words in angle brackets below represent values supplied by the application. Never copy values between calls.
|Command|What the backend checks or does|
|---|---|
|HANGUP <code>|Looks up the call and requests termination.|
|APPROVE <code> <token>|Checks the bound credential and current transfer eligibility.|
|YES <code>|Records confirmation on the configured independent channel. It does not grant a transfer.|
|IMPOSTOR <code>|Records a denial and adds risk. The first authenticated kinship answer wins.|

## What the senior should do

If pressured, hang up. In a tested conference deployment, 9 is intended to request containment. Do not rely on that digit in a direct transfer or an unverified live bridge. A missing text or warning does not mean the caller is safe.

# 05. Architecture and trust boundaries

## The live call path

The caller reaches Twilio, which sends a signed request to FastAPI. The response contains TwiML, the XML instructions for the call. ConversationRelay opens a WebSocket for speech events and spoken responses. The backend keeps state in Redis.
|Component|Responsibility and boundary|
|---|---|
|Twilio Voice and Messaging|Delivers calls, transcriptions, synthesized speech, status callbacks and SMS. Delivery can fail independently of local state.|
|FastAPI and the relay|Authenticate requests, normalize and redact input, coordinate turns and call the provider. The server chooses destinations.|
|Claude screener and classifier|One task produces conversational text. Another proposes evidence categories and quotes. Neither task holds an approval credential.|
|Policy and Redis|Apply fixed weights, track current and peak risk, reserve actions and reject stale transitions. Redis transactions prevent concurrent updates from silently overwriting one another.|
|Next.js caregiver dashboard|Reads redacted events through server-sent events (SSE). It sends authenticated HTTP requests for actions. The voice WebSocket is a separate channel.|

## The evidence path

Optional capture retains a limited set of typed events in process memory. On closure it offers a batch to a bounded delivery buffer. A dedicated Redis queue feeds the signer. PostgreSQL stores the sealed record. A separate reader checks the record before displaying or exporting it.

> The voice application does not wait for a database insert or signature. A missing evidence record can therefore mean capture failed. It does not mean that nothing happened.

## Three different demonstrations

The judge sandbox plays scripted scenarios on allowlisted phones. The Whisper fixture drives application handlers with a simulated provider. The vault demo signs and verifies synthetic data using real cryptographic libraries. Only the first of these initiates a real outbound telephone call.

# 06. Risk scoring and evidence quality

## From speech to a policy decision

The classifier proposes a category, a caller turn and a quote. The verifier checks the turn and policy version. It normalizes text and accepts a quote only if that text occurs in the referenced caller turn. A real substring can still be interpreted incorrectly. Review it in context.
|Verified category|Points|Example of relevant behavior|
|---|---|---|
|Authority impersonation|25|Claiming official authority to gain compliance|
|Family emergency|25|A relative supposedly needs immediate help|
|Suspicious payment|30|Asking for a wire or gift cards|
|Urgency or threat|15|Demanding immediate action|
|Secrecy|20|Discouraging contact with family|
|Credentials or OTP|25|Requesting a private verification code|
|Remote access|20|Asking to install a remote-control tool|

## Calculation

Each category contributes once. The application keeps earlier verified categories outside the current transcript window and updates evidence inside it. It caps the category sum at 100, adds named adjustments, then limits current risk to 0–100. Peak risk is the highest value reached.

## What changes at each threshold

Below 40, normal screening is possible. From 40 through 69, the screener uses the review path. At a peak of 70 or higher, transfer is locked for the rest of that call. For example, a later reduction from 75 to 35 cannot restore eligibility.

Already transferred and closed calls have special handling. A late identity update can change the recorded risk without automatically reopening a closed call or pulling someone out of a conference. Containment during a transfer is a separate action.

## Why repeat requests still matter

Repeating the same category does not repeatedly add its points. Evidence from a newer turn can still invalidate an outstanding approval. This distinction protects against approving a conversation that has changed.

# 07. Identity, telephone signals and liveness

## Treat each result as one piece of evidence
|Observation|Adjustment|Interpretation|
|---|---|---|
|Failed attestation or explicit No-TN-Validation|+15|An absent field alone gives zero. A passed result does not identify the speaker.|
|Non-fixed VoIP line|+10|Optional Lookup signal. Legitimate callers can use the same line type.|
|Caller-name mismatch|+10|Optional signal when a personal name on file shares no normalized word with the stated name.|
|Authenticated IMPOSTOR reply|+50|The trusted channel disputes the family claim.|
|Failed safe-word challenge|+25|Two keypad attempts are permitted. A deadline applies to an active challenge.|
|Failed liveness check|+25|The response fails the timed phrase check.|
|YES plus passed safe word|−40|Both conditions must hold. A high peak still blocks transfer.|

## Name lookup

With LOOKUP_ENABLED=1, a statement such as “my name is …” or “this is … speaking” can trigger a caller-name lookup for a +1 number. “This is urgent” does not qualify. A +1 prefix does not guarantee US caller-name data. Business names, placeholders, missing data and lookup errors add zero.

The relay checks the stated name once per conversation session. The cache uses a hashed number and unsalted name-word hashes for one hour. Common names may be recoverable by guessing. Keep Redis private and avoid treating these hashes as anonymous data.

## Independent checks

The kinship flow uses a configured trusted contact and an optional keypad challenge. No reply leaves identity unresolved. During Review, the liveness prompt asks for three fresh words in order within 20 seconds. An adaptive impersonator may respond successfully. The challenge tests responsiveness and cannot authenticate a voice.

# 08. Authorization and call-state recovery

## Why approval can expire before the timer

The dashboard first requests a credential for the selected call and action. The backend binds the action to that call. It checks current state again when the credential is redeemed. The default lifetime is 120 seconds. The constructor permits up to 300 seconds. Do not assume a five-minute window.
|State|Operational meaning|
|---|---|
|SCREENING|The backend is gathering evidence. Transfer requires a completed assessment and caregiver approval.|
|REVIEW|Use clarifying questions, liveness and independent checks.|
|AWAITING_APPROVAL|A transfer credential exists. Review constraints still apply when current risk is 40 or higher.|
|APPROVED_TRANSFER|The transfer has been authorized. Telephone connection and acceptance are separate events.|
|CONTAINMENT|Further transfer is locked. Check whether the provider confirmed the requested redirect.|
|MESSAGE_CLOSED|Processing is closed. Late events must not revive the call.|

## Concurrency and retries

Redis watches the call state and approval key in one transaction. New risk can cancel an approval while a text is in transit. A credential for Hang up cannot be redeemed as Contain. Repeated commands should not cause a second dial or second containment transition.

## When the phone service fails

If a transfer update fails, the application attempts to cancel the transfer state and return to screening. It leaves the credential consumed. Check the call before requesting another approval. An unanswered senior leg in conference mode can also return the caller to screening.

If a containment redirect fails, the risk lock remains in place. A caregiver request returns HTTP 502. For a senior-initiated request, the alert can warn that the senior may still be connected. The caregiver must check the telephone connection directly.

# 09. Guardian Whisper and the fallback

## How the conference is intended to work

1. On an approved transfer, the backend creates a random room and maps it to the caller in Redis. It instructs Twilio to join the caller to a conference.

2. A signed participant-join callback for the caller triggers the senior leg. A one-time claim prevents duplicate dialing. The configured ringing timeout is 30 seconds.

3. The backend adds a TwiML app participant as coach, targeting the senior side of the conference. The app receives the opaque room ID as coachRoom.

4. The signed webhook and coach WebSocket each check that the room maps to an approved transfer. The optional media relay uses Redis Pub/Sub to connect signed streams across workers.

5. The application chooses a fixed warning. Only the senior phone stream can initiate containment in media mode. Pressing 9 releases the senior. The signed Dial action checks a one-time authorization before returning the caller to the containment relay.

## Limits on speech

The warning order is credentials, payment, remote access, secrecy, then urgency. Each category has a 30-second cooldown. A maximum of three assessments run concurrently on the coach socket. The coach leg has a 3,600-second upper bound. That limit is not a dollar cap.

## Choose a transfer mode
|Mode|What the family can expect|
|---|---|
|WHISPER_BRIDGE=1|Conference and optional coach. The main call can continue after coach failure. The senior transfer text is suppressed. Live private audio and digit forwarding still require proof.|
|WHISPER_BRIDGE=0|Direct transfer without live listening. SENIOR_TRANSFER_SMS=1 optionally sends one fixed message selected by risk. Failure to send it does not cancel the transfer.|
|Both modes|The caregiver can request Contain during an approved transfer. The dashboard requires an action-specific token.|

> A WebSocket send confirms that software emitted a warning. Only a controlled listening test can show who actually heard it.

# 10. Quantum Evidence Vault

## Why the vault exists

A reviewer may receive a changed excerpt, an incomplete event list or an edited risk score. The vault lets a reviewer check a bundle against trusted public keys. It uses post-quantum signatures on conventional computers. It does not run a quantum fraud classifier or require quantum hardware.

## How a record is sealed

1. At the inbound voice webhook, the capture process creates an opaque incident ID. It retains risk transitions, selected identity outcomes, action results and approved text only. A missing phrase is shown as omitted.

2. Each event includes sequence, time and structured data. On closure, the worker checks order and count. It adds the incident ID and previous digest, starting with 64 zero characters, then hashes the canonical event bytes with SHA-256.

3. A manifest binds the incident, owner, event count, final digest, closure time, policy, schema and signing key IDs. Ed25519 and ML-DSA-65 both sign the same canonical manifest. The worker verifies the result before inserting it.

4. An independent verifier recomputes the chain and checks the expected owner and incident against a separately trusted public-key registry. Both signatures and the entire chain must pass.

## Why a changed copy can show two valid signatures

Editing an event changes the chain. The original signed manifest can remain untouched, so its two signature checks may still pass. The overall verdict must fail. The first inconsistent link can be the event following the edited one.

## Limits on the claim

Signatures establish integrity relative to trusted keys. They do not guarantee truthful speech, completeness of the original capture, a trusted timestamp, or the absence of an older valid archive. Independent receipts or checkpoints are necessary to detect whole-record removal or rollback. Encryption and key management are separate requirements.

# 11. What you need

## Choose the smallest environment for the task
|Goal|Required resources|
|---|---|
|Read or review|This guide and the repository. No telephone account is needed.|
|Run automated tests|Python 3.11 or 3.13, a virtual environment, development dependencies, Node.js 22 and npm. Most provider interactions use test doubles.|
|Run the vault lab|Docker Desktop with Linux containers, Python 3.13, loopback port 3317, local test keys and Chrome with Playwright for the browser test.|
|Run a live pilot|A stable HTTPS and WSS host, private Redis, a voice and messaging number, Twilio credentials, Anthropic access, a caller and separate senior and caregiver endpoints.|
|Test private coaching|A TwiML app, signed conference callbacks, shared private Redis, two independent devices and a way to end all legs.|

## People and responsibilities

A caregiver decides whether a call should proceed. A senior and a separate caller confirm what each side heard. An operator watches call records, costs and failures. An evidence custodian manages keys, access and deletion. One person may perform several roles in a lab. Live privacy testing needs distinct listeners.

## Budget and service readiness

Agree on a spending limit and obtain consent for the exact test destinations before dialing. Include voice, conference, streaming, speech, messaging, Lookup and model usage. Provider charges can post late.

A usage alert can arrive after charges accrue. Before spending, verify rates for the account and destination, enforce short per-leg limits and a run count, and reserve room for billing increments. Stop if the ceiling cannot be enforced. The isolated lab needs neither a telephone call nor an SMS.

## Access prerequisites

Confirm legitimate use of the numbers, consent for the test, available messaging registration and a fallback contact plan. A prior delivered text does not guarantee delivery for a new campaign or destination.

# 12. Start the core application locally

## Prepare configuration once

Open PowerShell in the repository root. Check for an existing .env file before copying the template. Keep credentials out of screenshots, Git and build contexts. Resolve duplicate settings so a placeholder cannot override a real value.
```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build
docker compose ps

Invoke-RestMethod http://127.0.0.1:8000/readyz
```

The expected readiness response contains status ready. Open http://127.0.0.1:3000 for the caregiver dashboard. Enter the dashboard bearer token. Do not use a Twilio authentication token here. A healthy backend can show no calls until the event stream receives one.

## Configuration map
|Setting|What to supply|
|---|---|
|PUBLIC_BASE_URL|Stable public HTTPS origin with no route suffix. It must match the origin used to sign incoming requests.|
|TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN|Matching account credentials. The token also validates inbound signatures.|
|TWILIO_PHONE_NUMBER|The Twilio service number in international format.|
|CAREGIVER_PHONE_NUMBER, SENIOR_PHONE_NUMBER|The authorized recipient of caregiver messages and the intended transfer destination. Use separate test phones.|
|ANTHROPIC_API_KEY, ANTHROPIC_MODEL|Provider credentials and a supported model available to the account.|
|REDIS_URL, DASHBOARD_TOKEN|Private Redis address and a long random caregiver secret. Compose uses its internal Redis service.|

## Safe first start

Keep optional flags off, including LOOKUP_ENABLED, WHISPER_BRIDGE, COACH_SPIKE, SANDBOX_ENABLED and EVIDENCE_VAULT_ENABLED. Review local values because prior experiments may have enabled them. Recreate the relevant containers after changing environment settings. To stop the core services, use docker compose stop.

# 13. Connect Twilio and prove the live bridge

## Configure the public origin

Replace HOST below with the public host used by PUBLIC_BASE_URL. Preserve HTTPS paths, queries, WebSocket upgrades and the Twilio signature header. The local Redis and backend ports should stay private behind a trusted proxy.
|Provider setting|Destination and purpose|
|---|---|
|Incoming voice|POST https://HOST/twilio/voice returns call instructions.|
|Voice status|POST https://HOST/twilio/status closes finished calls.|
|Incoming messages|POST https://HOST/twilio/sms handles authorized replies.|
|TwiML application voice|POST https://HOST/twilio/whisper validates the approved room and starts the coach or media stream.|

## Project-specific setup

For a supervised test, connect all backend workers to the same private Redis. Set COACH_APP_SID to the SID of the TwiML application configured above. Keep production credentials in a secret manager.
```dotenv
WEB_CONCURRENCY=2
SENIOR_MEDIA_BRIDGE=1
WHISPER_BRIDGE=1
```


Keep access logs and traffic inspection off. Set both bridge flags to zero to return to direct transfer after draining calls.

## Live acceptance procedure

1. Confirm the public readiness route, available budget, approved destinations, independent listeners and a manual stop method. Use a fictional script with no real codes.

2. Place a controlled inbound call. Have the caregiver approve it. Verify one senior dial and one coach attempt. Check that the signed webhook resolves the expected room.

3. Speak a synthetic code request. Confirm the coach receives the intended speech, the senior hears the warning and the caller does not. Measure delay from the final relevant transcript.

4. Press 9 on the senior’s actual keypad. Confirm that the senior disconnects, the caller returns to containment and no further transfer is possible. End every leg and reconcile cost. Use direct transfer if any gate fails.

# 14. Run the isolated evidence demonstration

## Use the existing lab

Open http://127.0.0.1:3317/vault. Retrieve the local lab access value from .vault-local/access.txt. Keep that file private. Choose Synthetic · SS-2027-0042, inspect the three checks, simulate tampering, restore the original, then export the verified JSON. Lock the vault when finished.

## Reproduce on a clean Windows machine

Use an activated Python 3.13 environment and Docker Desktop. Run these commands from the repository root. Provision keys and initialize roles only once. Do not replace an existing lab directory.
```powershell
python -m pip install -r requirements-dev.txt -c constraints.txt
python -m pip install playwright==1.66.1
python -m backend.vault.setup_local
docker compose -f compose.vault.yaml up -d --wait db queue
docker compose -f compose.vault.yaml build worker fixture dashboard
docker compose -f compose.vault.yaml run --rm init
docker compose -f compose.vault.yaml up -d worker reader dashboard
docker compose -f compose.vault.yaml run --rm fixture
docker compose -f compose.vault.yaml run --rm fixture python -m backend.vault.fixture --whisper
$env:VAULT_CHECK_WHISPER='1'
python scripts/vault_e2e.py
```

## Check the export without the dashboard

Use the separately provisioned public registry, expected ID and expected owner. The test writes the following example under the ignored lab directory. The command is one line.
```powershell
python -m backend.vault.crypto .vault-local/original.json .vault-local/trust/registry.json SS-2027-0042 lab
```

Exit 0 indicates success. Repeating the check with changed.json must return 1. Never import trust keys solely from the bundle being examined. Use docker compose -f compose.vault.yaml stop to stop this lab independently of the call screener.

# 15. Interface and source-code map

## Where a request goes

In the table, {sid} means the selected call identifier. The actions use POST unless another method is shown. The caregiver bearer token and the vault token have different audiences and must stay separate.
|Interface|Owner and expected behavior|
|---|---|
|GET /healthz and /readyz|main.py checks application liveness and a bounded Redis ping. A ready response does not test Twilio or the model.|
|/twilio/voice, /sms, /status under the Twilio prefix|twilio_webhooks.py authenticates signed forms, creates TwiML and applies permitted message commands.|
|WSS /ws/relay|ws_relay.py handles caller turns, interruptions, liveness, classification and conversation deadlines.|
|GET /api/events|dashboard_api.py streams redacted events with a cursor. A reconnect can resume from a previous event ID.|
|/api/calls/{sid}/token|Requests a credential for transfer, hangup or contain. Send the returned token to the matching action on that call.|
|/api/calls/{sid}/rose and PUT /api/safeword|Controls the neutral containment agent or stores a salted safe-word hash. The historic route name remains rose.|
|/twilio/conference, /twilio/senior-leg, /twilio/whisper and WSS /ws/whisper|whisper_bridge.py processes joins, unanswered legs, the SIP webhook and coach speech or keypad events.|
|GET /vault-api/incidents|Lists up to 100 recent records for the configured owner. Append /{incident} to verify and /{incident}/export to retrieve a verified bundle.|

## Developer starting points

Under backend/app, classifier.py validates quotes, state_machine.py owns transitions, security.py checks signatures and events.py publishes dashboard updates. Under backend/vault, capture.py buffers events, profile.py defines allowed fields, crypto.py seals and verifies, worker.py commits and api.py reads. The dashboard pages live under dashboard/app.

# 16. Engineering problems and resolutions

## What broke during development

These cases describe observed project issues and the preventive checks added afterward. A passing synthetic check does not certify the external phone network.
|Problem and impact|Resolution|How to confirm it stays fixed|
|---|---|---|
|A duplicate environment block replaced valid settings with placeholders.|Removed duplicate entries and matched the account, number and public origin.|Check that each required key has one active definition. Never print secrets.|
|Twilio required authentication for a SIP domain. The first coach call code supplied no credentials.|Created a dedicated list and passed credentials as separate participant parameters. Skip coaching if either secret is missing.|Check the participant request in a mock. Verify a restricted domain on a controlled live call.|
|A Review SMS moved a call to awaiting approval. That could remove Review handling prematurely.|Kept the risk-band check active while approval is outstanding. The change was merged in e5df779.|Hold a Review call pending and confirm fixed questions and the liveness check continue.|
|A room could look valid while referring to a call that had already closed or entered containment.|Check both the room mapping and approved-transfer state at join, SIP entry and socket setup.|Replay a delayed join. Expect no new senior or coach dial. An invalid SIP room receives Hangup.|
|Containment was recorded even when Twilio failed to confirm a redirect. The UI and SMS implied the senior had left.|Preserve the risk lock. Show an unconfirmed outcome and return 502 for the caregiver action. Warn the family when the senior initiates it.|Force provider failure. Check the warning, retained lock and independent Hang up action.|

## The design lesson

The application can know that it rejected another transfer while still being uncertain whether a telephone leg disconnected. These are different facts. Support staff should inspect the provider outcome as well as the internal policy state.

# 17. Evidence and dashboard problems

## What the lab revealed
|Observed failure|Change and verification|
|---|---|
|The isolated dashboard was running, but the host refused connections.|The internal-only network did not publish the review port. A separate review network now binds the dashboard to loopback. The signer and database stay private. Chrome reached the lab.|
|An idle Redis queue could expire as a whole after an hour.|Each payload now has its own expiry. The queue holds references. A retry reuses the job ID. A test expired one job and kept its neighbor available.|
|A job might be delivered twice after an interruption.|Commit before acknowledgment. The owner and incident ID identify one row. A repeated batch cannot replace it. Two deliveries yielded one new incident after recovery.|
|An export error could leave an old Verified result visible.|Clear the displayed result on error. A 401 also clears the session. Tests cover 401, 409 and 503.|
|The lab root opened the caregiver screen. Type checks also skipped JSX.|Lab builds redirect the root to /vault. The TypeScript include list now covers JSX and the vault declares its response shapes. Browser and type checks passed.|
|A test mock replaced both the vault and call-state Redis clients.|Limit the mock to the vault boundary. Exercise the call state independently with fake Redis and check the separate signer against real PostgreSQL.|

## A problem that remains open

A 64-event verification exceeded the proposed 10 ms p95 target on repeat runs. Profile canonicalization, event validation and signature checks independently. Compare the same fixture and machine after changes. Preserve the full validation policy and both signature checks.

## Recovery evidence

Docker Desktop stopped during a recovery exercise. Both original records survived. After restart, a paused worker allowed an incident to queue. Replaying the pending entry and resuming the worker produced one additional record and an empty queue.

# 18. Test evidence and acceptance criteria

## Local validation snapshot
|Check|Observed result|Interpretation|
|---|---|---|
|Backend and vault|395 tests passed. Combined line coverage 95.98%.|Above the proposed 95% target for the measured Python scope. Coverage does not prove correctness.|
|Dashboard|16 tests passed. Build, lint and expanded type checks passed.|Includes rejection and stale-verdict handling.|
|Synthetic bridge|10 events stored for the exercised incident.|Mock classifier and provider, real application WebSocket, containment and storage.|
|Tamper checks|17 defined mutations rejected. Browser edit failed and restore passed.|Covers the tested edits, missing signatures, ordering and completeness changes.|
|Interoperability|OpenSSL accepted Ed25519 and ML-DSA-65 signatures.|Independent signature check on the exported manifest. The application verifier also checks the chain.|

## Local benchmark

The Linux container used Python 3.13 on a 16-logical-CPU host. Each size used 10 warm-ups and 200 timed runs with in-memory keys. The 64-event input repeats synthetic assessments. These timings exclude delivery, network traffic and production key-service latency.
|Batch|Seal p95, goal ≤20 ms|Verify p95, goal ≤10 ms|
|---|---|---|
|4 events|2.15 ms, passed|1.76 ms, passed|
|64 events|13.42 ms, passed|13.15 ms, missed|

An earlier concurrent run measured 14.97 ms for 64-event verification. A miss persisted after other jobs stopped. Neither run measures the proposed two-second speech intervention target.

## Recheck after changes
```powershell
python -m pytest -q --cov --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

From dashboard, run npm ci, npm test, npm run lint, npm run typecheck and npm run build. Repeat the lab browser procedure on page 14.

# 19. Troubleshooting and safe recovery

## Start with the failing boundary
|Symptom|Check and recovery|
|---|---|
|No call reaches the app|Check docker compose ps and /readyz. Test the public host separately. A local success plus public 404 points to routing or tunnel configuration. Confirm that the incoming number targets this host.|
|403 on a webhook or rejected WebSocket|Compare the exact public scheme, host, path, query and configured signing account. Forward the signature header. Never bypass validation to make the test pass.|
|401 or 409 on a caregiver action|For 401, sign in with the correct token. For 409, reload state and review the latest evidence. Request a fresh credential only if the action remains appropriate.|
|No caregiver SMS|Check recipient configuration, provider delivery status, registration and error code. Confirm the expected alert band. Use the dashboard while investigating.|
|No whisper|Check the TwiML app, participant join events, room mapping, signed media streams and classifier configuration.|
|No incident visible|Check the lab owner, access token, expiry, both capture flags, call closure, queue, worker and trust registry. Redis readiness alone does not prove sealing.|
|Verification fails|Preserve the original. Check the expected owner, incident and trusted key history. Compare sequence and count. Do not re-sign a suspect copy to clear an error.|

## Incident procedure

First protect the person. If a redirect is uncertain, request hangup and verify the senior’s status independently. Stop further test calls. Record only redacted references, time and outcome. Separate credentials from incident material.

If the vault causes operational problems, disable capture and recreate the voice service during a safe window. Preserve the queue, database, exports and trust registry for investigation. Do not erase volumes or regenerate keys as a routine recovery step.

# 20. Release decision and next work

## What can be shown today

Use the isolated lab to demonstrate a synthetic call, a warning request, the containment transition, a verified export and detection of an edited copy. Clearly label the phone provider and classifier simulations. The vault does not establish the truth of a transcript.

## Gates before a real deployment
|Owner|Required evidence before proceeding|
|---|---|
|Telephony lead|Verify private playback, senior exit and the caller's containment response on independent devices. Confirm the signed callback and relay events before release.|
|Service operator|Stable TLS and WebSockets, correct client-IP forwarding, health monitoring, bounded costs, confirmed message delivery and a tested rollback.|
|Privacy owner|Approved capture policy, consent workflow, access review, retention schedule and tested deletion from databases, exports and backups.|
|Evidence custodian|Protected keys, separate trust distribution, rotation and revocation tests, tenant isolation and independent receipts for rollback detection.|
|Engineering lead|Durable capture across process failures, gap reconciliation, performance retest, reviewed changes and passing CI on the release commit.|

## Capacity and known limits

The prototype assumes a single capture process. It tracks 64 calls for up to two hours, 256 events per incident and 32 buffered batches. The separate Redis queue holds 64 references. A process failure before delivery can lose evidence. The lab hides expired records after 24 hours. Physical deletion requires the retention job.

## Further reading

Start with README.md, docs/API.md, docs/DEPLOY.md and docs/QUANTUM-VAULT.md. The design history is under docs/design/adrs. Read ADR-020 for the coach experiment, ADR-021 for telephone signals and ADR-027 for bridge behavior. FR-020 under docs/requirements/functional defines the vault acceptance criteria.

The signature and encoding profiles are NIST FIPS 204, RFC 8032 and RFC 8785. The source notes in the editable Markdown edition link to those publications.

[ML-DSA standard](https://csrc.nist.gov/pubs/fips/204/final) · [Ed25519](https://www.rfc-editor.org/rfc/rfc8032.html) · [Canonical JSON](https://www.rfc-editor.org/rfc/rfc8785.html)
