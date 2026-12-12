---
id: "NFR-006"
title: "Observability: structured logs and health endpoint"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P2"
status: "accepted"
implementation_status: "planned"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/main.py"]
test_files: []
verification_method: "code-review"
---

# NFR-006: Observability (ISO/IEC 25010 analysability)

## Current state
No structured logging, health endpoint or metrics exist (`backend/app/main.py`). The only liveness signal is the 15 s dashboard SSE heartbeat.

## Requirements (planned)
1. The service SHALL expose a health/readiness endpoint that reports Redis reachability. Response-time target TBD (open decision).
2. The service SHALL emit structured logs for call lifecycle, rejected signatures, classifier failures and Twilio REST errors, and logs SHALL contain no PII (per NFR-002). Format and sink TBD (open decision).
3. The service SHOULD expose a defined metric set with alert thresholds; target TBD (open decision).
