"""Phone-transcript mock. Its own process. Frames go out on a WebSocket; the API parses the final transcript."""

from __future__ import annotations

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app.llm import chat

app = FastAPI(title="Care advocate mock")

GENERATED = """You write a short phone transcript.
The speakers are "Care Advocate" and "Office".
The Office must state the outcome in plain words, using the facts below.
Do not mention being a model, a simulation, or a planted outcome.
Three or four lines. No markdown.
"""


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "service": "mock"}


@app.websocket("/calls")
async def calls(socket: WebSocket) -> None:
    await socket.accept()
    try:
        body = await socket.receive_json()
        planted = body.get("planted") or {}
        facts = "\n".join(f"{key}: {value}" for key, value in planted.items())
        transcript = await chat(
            GENERATED,
            f"Party: {body.get('party')}\nObjective: {body.get('objective')}\nFacts the Office must convey:\n{facts}",
            max_tokens=160,
        )
        for line in transcript.splitlines():
            if line.strip():
                await socket.send_json({"type": "frame", "text": line})
        await socket.send_json({"type": "final", "transcript": transcript})
    except WebSocketDisconnect:
        return
