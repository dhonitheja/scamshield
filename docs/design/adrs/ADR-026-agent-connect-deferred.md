# ADR-026: Twilio Agent Connect migration deferred

Status: Accepted (2026-12-19). Phase 7 of the 2.0 build prompt (optional, 3-day time box). Decision: **defer; no migration.**

## What Agent Connect is (docs read 2026-12-19)
- "Twilio Agent Connect (TAC) is an SDK that connects your LLM application to Twilio's communication channels, Conversation Memory, and Conversation Orchestrator." "TAC is not an agent runtime. It acts as middleware." https://www.twilio.com/docs/conversations/agent-connect/overview
- Python: `pip install twilio-agent-connect[server]`, import `tac`, Python 3.10+. FastAPI via `TACFastAPIServer`, which owns `POST /twiml`, `WebSocket /ws` (ConversationRelay), `POST /conversation-relay-callback` and `POST /webhook` (messaging). The app supplies `async def handle_message_ready(message, context, memory)` and returns a string that TAC routes to the channel. https://www.twilio.com/docs/conversations/agent-connect/build-with-tac
- Memory: Conversation Memory profiles hold traits and conversation summaries; with `memory_mode="always"` TAC recalls them every turn. "Traits don't expire." https://www.twilio.com/docs/conversations/memory
- "TAC tracks active conversations in instance-local memory"; shared stores are recommended for multiple instances.
- Not found in the docs read: release status (GA/beta), pricing, how DTMF, barge-in interrupts and `end` frames surface to the app, and hangup control. Escalation is to Flex via a Studio Flow.

## Why deferred
1. **Precondition not met.** The build prompt allows Phase 7 "only after Phases 1–6 pass". Phase 4 delivery (bridge, coach leg) still waits on the ADR-020 gate.
2. **The relay loop is the safety boundary.** `ws_relay` awaits the verified assessment before any word is spoken, redacts at ingress, handles `dtmf` (safe word, press 9 path), `interrupt` trimming, the transfer window, containment deadlines and the FR-015 auto-disconnect, all against the Redis state machine. TAC's model is message in, string out, on routes it owns. The docs read do not show DTMF, interrupt or end-of-call hooks, so moving the loop risks the "model has no call-control authority" and "never goes silent" invariants for no user-facing gain.
3. **New data store for caller content.** Conversation Memory would keep traits and summaries of what scammers and relatives say, in Twilio, with no expiry by default. That cuts against "no recording; PII masked before storage" and would need its own redaction, retention and deletion design.
4. **Unknowns that cost money or time:** no stated release status or price; SMS commands (`HANGUP`, `APPROVE`, `YES`/`IMPOSTOR`) are replay-protected, call-bound codes that TAC's generic messaging webhook would have to reproduce exactly.

A migration that keeps every invariant does not fit in 3 days; a partial one would weaken them.

## Revisit when
All of: Phases 1–6 complete; TAC docs show DTMF/interrupt/end hooks or let the app keep its own ConversationRelay socket; Conversation Memory can be disabled or given a short retention with redacted input; a stated release status and price. A first spike would be SMS-only with `memory_mode` off, behind a flag.

## STRIDE
No change: nothing was built, so the existing threat model stands.
