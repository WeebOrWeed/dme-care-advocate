"""Mock phone calls. A queue is the pub/sub: the generator publishes, the extractor consumes."""

from __future__ import annotations

import asyncio

from app.llm import chat, parse_json

GENERATED = """You write a short phone transcript.
The speakers are "Care Advocate" and "Office".
The Office must state the outcome in plain words, using the facts below.
Do not mention being a model, a simulation, or a planted outcome.
Six to ten lines. No markdown.
"""

EXTRACTED = """You extract structured fields from a phone transcript.
Return one JSON object and nothing else.
Use only facts the transcript actually says.
confidence is a number from 0 to 1.
If the office never answered, set reached to false or result to "no_answer" and confidence to 0.9.
"""


async def place_call(party: str, objective: str, planted: dict, schema_hint: str) -> tuple[str, dict]:
    queue: asyncio.Queue[str] = asyncio.Queue()

    async def publish() -> None:
        facts = "\n".join(f"{key}: {value}" for key, value in planted.items())
        transcript = await chat(
            GENERATED,
            f"Party: {party}\nObjective: {objective}\nFacts the Office must convey:\n{facts}",
        )
        await queue.put(transcript)

    async def consume() -> dict:
        transcript = await queue.get()
        raw = await chat(
            EXTRACTED,
            f"Objective: {objective}\nSchema: {schema_hint}\nTranscript:\n{transcript}",
            json_mode=True,
        )
        try:
            parsed = parse_json(raw)
        except ValueError:
            parsed = {"confidence": 0, "detail": "The transcript could not be parsed."}
        parsed["_transcript"] = transcript
        return parsed

    producer = asyncio.create_task(publish())
    try:
        parsed = await consume()
    finally:
        await producer
    transcript = parsed.pop("_transcript")
    return transcript, parsed
