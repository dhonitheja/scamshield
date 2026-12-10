# Milestone 1 API

## HTTP webhooks

Twilio submits `application/x-www-form-urlencoded` requests with the `X-Twilio-Signature` header. The server validates the external URL, original query string and all submitted fields with Twilio's request validator. Invalid signatures receive HTTP 403. Unsupported content types receive HTTP 415. [Twilio request signing](https://www.twilio.com/docs/usage/security)

| Route | Typical fields | Success |
| --- | --- | --- |
| `POST /twilio/voice` | `CallSid`, `From`, `To` | 200 with `application/xml` TwiML |
| `POST /twilio/status` | `CallSid`, `CallStatus` | 204 with an empty body, including on repeat delivery |

For a service configured at `https://screen.example.org`, the inbound voice response is equivalent to

```xml
<Response>
  <Connect>
    <ConversationRelay url="wss://screen.example.org/ws/relay" interruptible="speech"/>
  </Connect>
</Response>
```

## WebSocket protocol

Twilio connects to `/ws/relay` with its signature in the HTTP upgrade. The server checks it before accepting the socket. Each subsequent text frame contains one JSON object. [Twilio message reference](https://www.twilio.com/docs/voice/conversationrelay/websocket-messages)

| Twilio frame | Server behavior |
| --- | --- |
| `{"type":"setup","callSid":"CA123","sessionId":"VX123"}` | Required first frame. Starts a fresh conversation and sends the greeting. |
| `{"type":"prompt","voicePrompt":"I'm a neighbor.","last":true}` | Starts a reply using the conversation history. Partial transcripts update the idle timer without starting generation. |
| `{"type":"interrupt","utteranceUntilInterrupt":"May I have"}` | Cancels any outstanding reply and keeps exactly the supplied text in the current assistant turn. An empty string removes that turn. |
| `{"type":"error","description":"Provider error"}` | Closes the screening session with code 1011. |

The server sends incremental replies as text messages, preserving spaces between fragments. A final token ends the talk cycle.

```json
{"type":"text","token":"How do you know the resident?","last":false}
```

```json
{"type":"text","token":"","last":true}
```

## Timeouts and disconnects

| Condition | Result |
| --- | --- |
| Missing setup for 15 seconds, duplicate setup or malformed JSON | Socket closes with code 1008. |
| No caller speech for 15 seconds with no reply generating, or a blank final prompt | Server asks once if the caller is still there. |
| Second consecutive idle interval or blank final prompt | Server sends `{"type":"end"}` and closes normally. Caller speech resets the silence count. |
| Anthropic generation exceeds 12 seconds or the provider fails | Server finishes the talk cycle with a request to repeat the reason for the call. The caller can respond on the same socket. |
| Peer disconnects | Server cancels active generation and releases session state. |

For environment settings and the live-call procedure, see the [architecture guide](ARCHITECTURE.md).
