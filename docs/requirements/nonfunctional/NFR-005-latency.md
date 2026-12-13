---
id: "NFR-005"
title: "Latency: streamed, verified-before-speak replies"
type: "nonfunctional"
category: "performance"
focus_track: "quality"
priority: "P1"
status: "accepted"
implementation_status: "planned"
version: "1.1"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py", "backend/app/classifier.py"]
test_files: ["tests/test_ws_relay.py"]
verification_method: "test"
---

# NFR-005: Latency (ISO/IEC 25010 time behaviour)

## Current behaviour (facts)
- Replies stream from the screener (`ws_relay.py:34`).
- Speech waits for the turn assessment (classifier up to 8 s, `classifier.py:79`), then the first LLM token; hard ceiling 12 s (`ws_relay.py:25`).
- Interruption trims history to the spoken prefix (`ws_relay.py:58-63`).

## Requirements
1. Replies SHALL stream to the caller token-by-token (implemented).
2. A reply SHALL NOT be spoken before its turn assessment resolves or times out (implemented, verified-before-speak).
3. Time to first spoken word SHOULD stay within a stated budget: p95 target TBD (open decision); no target exists in IDEA.md or code. Measurement method TBD (open decision). Option to weigh: speak a fixed holding phrase while awaiting assessment.
