import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from app import db
from app.fixture import SCENARIOS
from app.graph import reset_case, resume, run_case
from app.llm import load_env
from app.store import store

ROOT = Path(__file__).resolve().parent
load_env()

app = FastAPI(title="Care Advocate")


class CreateCase(BaseModel):
    scenario: str = "happy"


class PatientDecision(BaseModel):
    action: str
    message: str = ""


class HumanDecision(BaseModel):
    action: str
    note: str = ""


@app.on_event("startup")
async def startup() -> None:
    try:
        db.ensure_schema()
    except Exception:
        store.db_error = "schema"


@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/health")
async def health():
    database = "memory"
    if store.db_error:
        database = "memory"
    else:
        try:
            database = "dme"
            db.ping()
        except Exception:
            database = "memory"
    return {"ok": True, "database": database}


@app.post("/cases")
async def create_case(body: CreateCase | None = None):
    current = store.active()
    if current:
        return JSONResponse(store.snapshot(current["case_id"]))
    scenario = (body.scenario if body else None) or "happy"
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=400, detail="Unknown scenario")
    case = store.create(scenario)
    store.tasks[case["case_id"]] = asyncio.create_task(run_case(case["case_id"]))
    return JSONResponse(store.snapshot(case["case_id"]), status_code=201)


@app.get("/cases/{case_id}")
async def get_case(case_id: str):
    if case_id not in store.cases:
        raise HTTPException(status_code=404, detail="Unknown case")
    return store.snapshot(case_id)


@app.get("/cases/{case_id}/events")
async def list_events(case_id: str, after: int = 0):
    if case_id not in store.cases:
        raise HTTPException(status_code=404, detail="Unknown case")
    return [event for event in store.events[case_id] if event["seq"] > after]


@app.get("/cases/{case_id}/events/stream")
async def stream_events(case_id: str):
    if case_id not in store.cases:
        raise HTTPException(status_code=404, detail="Unknown case")
    queue = store.subscribe(case_id)

    async def generate():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                payload = json.dumps(event)
                yield f"id: {event['seq']}\ndata: {payload}\n\n"
        finally:
            store.unsubscribe(case_id, queue)

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/cases/{case_id}/patient")
async def patient_decision(case_id: str, body: PatientDecision):
    case = _require(case_id)
    if case.get("waiting_on") != "patient":
        raise HTTPException(status_code=409, detail="The case is not waiting on the patient")
    if body.action not in {"continue", "cancel"}:
        raise HTTPException(status_code=400, detail="action must be continue or cancel")
    await resume(case_id, {"action": body.action, "message": body.message})
    return store.snapshot(case_id)


@app.post("/cases/{case_id}/human")
async def human_decision(case_id: str, body: HumanDecision):
    case = _require(case_id)
    if case.get("waiting_on") != "human":
        raise HTTPException(status_code=409, detail="The case is not escalated")
    if body.action not in {"resume", "cancel"}:
        raise HTTPException(status_code=400, detail="action must be resume or cancel")
    await resume(case_id, {"action": body.action, "note": body.note})
    return store.snapshot(case_id)


@app.post("/cases/{case_id}/reset")
async def reset(case_id: str):
    _require(case_id)
    await reset_case(case_id)
    return store.snapshot(case_id)


@app.post("/cases/{case_id}/acknowledge")
async def acknowledge(case_id: str):
    case = _require(case_id)
    if case["status"] != "delivered":
        raise HTTPException(status_code=409, detail="The wheelchair has not been delivered")
    case["acknowledged"] = True
    await store.emit(
        case_id,
        "coinsurance.acknowledged",
        "Eleanor Martinez",
        "Eleanor acknowledged the illustrative 20% coinsurance. The supplier bills Medicare.",
    )
    return store.snapshot(case_id)


def _require(case_id: str) -> dict:
    if case_id not in store.cases:
        raise HTTPException(status_code=404, detail="Unknown case")
    return store.cases[case_id]
