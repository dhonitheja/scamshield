"""Per-connection ConversationRelay screening loop."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import dataclass, field

from anthropic import AsyncAnthropic
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .personas import GREETING, SCREENER_PROMPT
from .security import valid_ws_signature

router = APIRouter()
SILENCE_SECONDS = 15
RESPONSE_SECONDS = 12
REPROMPT = "Are you still there? Please tell me the reason for your call."
FALLBACK = "Could you please repeat the reason for your call?"
History = list[dict[str, str]]


async def stream_reply(history: History) -> AsyncIterator[str]:
    # Anthropic conversations start with the first caller turn, after the greeting.
    first_user = next(i for i, turn in enumerate(history) if turn["role"] == "user")
    async with AsyncAnthropic(max_retries=0) as client:
        async with client.messages.stream(
            model=os.environ["ANTHROPIC_MODEL"],
            max_tokens=120,
            system=SCREENER_PROMPT,
            messages=history[first_user:],
        ) as response:
            async for token in response.text_stream:
                if token:
                    yield token


@dataclass
class Conversation:
    history: History = field(default_factory=list)
    playback: dict[str, str] | None = None

    def begin_speech(self) -> None:
        self.playback = {"role": "assistant", "content": ""}
        self.history.append(self.playback)

    def interrupt(self, spoken: str) -> None:
        if self.playback is not None:
            self.playback["content"] = spoken
            if not spoken:
                self.history.pop()
            self.playback = None

    async def speak(self, ws: WebSocket, token: str, last: bool) -> None:
        assert self.playback is not None
        self.playback["content"] += token
        await ws.send_json({"type": "text", "token": token, "last": last})

    async def answer(self, ws: WebSocket, context: History) -> None:
        try:
            async with asyncio.timeout(RESPONSE_SECONDS):
                async with aclosing(stream_reply(context)) as tokens:
                    async for token in tokens:
                        await self.speak(ws, token, last=False)
        except WebSocketDisconnect:
            raise
        except Exception:
            # Close the current talk cycle even when the provider stalls mid-sentence.
            await self.speak(ws, " " + FALLBACK, last=True)
            return
        await self.speak(ws, "" if self.playback["content"] else FALLBACK, last=True)


async def cancel(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@router.websocket("/ws/relay")
async def relay(ws: WebSocket) -> None:
    if not valid_ws_signature(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    session = Conversation()
    reader = reply = None
    try:
        setup = await asyncio.wait_for(ws.receive_json(), SILENCE_SECONDS)
        if not isinstance(setup, dict) or setup.get("type") != "setup" or not setup.get("callSid"):
            await ws.close(code=1008)
            return
        session.begin_speech()
        await session.speak(ws, GREETING, last=True)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SILENCE_SECONDS
        reprompted = False
        while True:
            if reader is None:
                reader = asyncio.create_task(ws.receive_json())
            pending = {reader, reply} if reply else {reader}
            done, _ = await asyncio.wait(
                pending, timeout=None if reply else max(0, deadline - loop.time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if reply is not None and reply in done:
                await reply
                reply = None
                deadline = loop.time() + SILENCE_SECONDS
            if reader in done:
                msg = reader.result()
                reader = None
                if not isinstance(msg, dict):
                    raise ValueError("invalid event")
                kind = msg.get("type")
                if kind == "interrupt":
                    spoken = msg.get("utteranceUntilInterrupt")
                    if not isinstance(spoken, str):
                        raise ValueError("invalid interrupt")
                    await cancel(reply)
                    reply = None
                    session.interrupt(spoken)
                    deadline = loop.time() + SILENCE_SECONDS
                    continue
                if kind in ("error", "setup"):
                    await ws.close(code=1011 if kind == "error" else 1008)
                    return
                if kind == "prompt":
                    prompt = msg.get("voicePrompt")
                    if not isinstance(prompt, str):
                        raise ValueError("invalid prompt")
                    if prompt.strip():
                        deadline = loop.time() + SILENCE_SECONDS
                        reprompted = False
                        if msg.get("last") is True:
                            await cancel(reply)
                            session.history.append({"role": "user", "content": prompt})
                            context = [turn.copy() for turn in session.history if turn["content"]]
                            session.begin_speech()
                            reply = asyncio.create_task(session.answer(ws, context))
                    elif msg.get("last") is True and reply is None:
                        deadline = loop.time()
            if reply is None and loop.time() >= deadline:
                if reprompted:
                    await ws.send_json({"type": "end"})
                    await ws.close()
                    return
                session.begin_speech()
                await session.speak(ws, REPROMPT, last=True)
                reprompted = True
                deadline = loop.time() + SILENCE_SECONDS
    except WebSocketDisconnect:
        pass
    except (ValueError, KeyError, TimeoutError):
        await ws.close(code=1008)
    finally:
        # A failed reader has already delivered its exception through result().
        if reader is not None and not reader.done():
            await cancel(reader)
        if reply is not None and not reply.done():
            await cancel(reply)
