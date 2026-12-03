"""Phone calls. The mock process writes the transcript over a WebSocket. This process parses it."""

from __future__ import annotations

import json
import os

import websockets

from app.llm import chat, load_env, parse_json

EXTRACTED = """You extract structured fields from a phone transcript.
Return one JSON object and nothing else.
Use only facts the transcript actually says.
confidence is a number from 0 to 1.
If the office never answered, set reached to false or result to "no_answer" and confidence to 0.9.
"""


def mock_url() -> str:
    load_env()
    return os.environ.get("MOCK_WS_URL", "ws://127.0.0.1:8001/calls")


async def fetch_transcript(party: str, objective: str, planted: dict) -> str:
    frames: list[str] = []
    transcript = ""
    async with websockets.connect(mock_url(), open_timeout=60, close_timeout=5, max_size=2_000_000) as socket:
        await socket.send(json.dumps({"party": party, "objective": objective, "planted": planted}))
        async for raw in socket:
            message = json.loads(raw)
            if message.get("type") == "frame":
                frames.append(message.get("text") or "")
            elif message.get("type") == "final":
                transcript = message.get("transcript") or ""
                break
    return transcript or "\n".join(frames)


async def place_call(party: str, objective: str, planted: dict, schema_hint: str) -> tuple[str, dict]:
    transcript = await fetch_transcript(party, objective, planted)
    raw = await chat(
        EXTRACTED,
        f"Objective: {objective}\nSchema: {schema_hint}\nTranscript:\n{transcript}",
        json_mode=True,
    )
    try:
        parsed = parse_json(raw)
    except ValueError:
        parsed = {"confidence": 0, "detail": "The transcript could not be parsed."}
    return transcript, parsed
