"""In-memory case store. Supabase schema dme is a mirror, not the source of truth for the running graph."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from app import db
from app.fixture import EQUIPMENT, ILLUSTRATIVE_APPROVED_USD, ILLUSTRATIVE_OWED_USD, PATIENT, PCP
from app.policy import PATIENT_TIMEOUT_SECONDS, QUIET_TIMEOUT_SECONDS, rank_suppliers

ACTIVE = {"running", "waiting_patient", "waiting_human"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self) -> None:
        self.cases: dict[str, dict] = {}
        self.events: dict[str, list[dict]] = {}
        self.subscribers: dict[str, list[asyncio.Queue]] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.timeouts: dict[str, asyncio.Task] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.db_error: str | None = None

    def lock(self, case_id: str) -> asyncio.Lock:
        return self.locks.setdefault(case_id, asyncio.Lock())

    def active(self) -> dict | None:
        for case in self.cases.values():
            if case["status"] in ACTIVE or case.get("waiting_on"):
                return case
        return None

    def create(self, scenario: str) -> dict:
        case_id = uuid4().hex[:12]
        case = {
            "case_id": case_id,
            "scenario": scenario,
            "status": "running",
            "phase": "rank",
            "waiting_on": None,
            "created_at": now(),
            "patient": dict(PATIENT),
            "equipment": dict(EQUIPMENT),
            "pcp": {
                **PCP,
                "order_status": "not_received",
                "code": None,
                "calls": 0,
                "corrections": 0,
                "detail": "Written order not submitted. Verbal order is in the chart.",
                "wait": False,
            },
            "suppliers": rank_suppliers(),
            "selected_supplier": None,
            "availability_calls": 0,
            "handoff_calls": 0,
            "silent_streak": 0,
            "flip": "pcp",
            "patient_asked": False,
            "patient_unreachable": False,
            "patient_answered": False,
            "acknowledged": False,
            "escalation": None,
            "escalate_as": None,
            "human_answered": False,
            "resume": None,
            "watch_chase": 0,
            "next_action": "Rank the supplier directory",
        }
        self.cases[case_id] = case
        self.events[case_id] = []
        self.subscribers[case_id] = []
        return case

    def get(self, case_id: str) -> dict:
        return self.cases[case_id]

    async def emit(self, case_id: str, type_: str, party: str, summary: str, **detail) -> dict:
        case = self.cases[case_id]
        event = {
            "seq": len(self.events[case_id]) + 1,
            "ts": now(),
            "type": type_,
            "party": party,
            "summary": summary,
            **detail,
        }
        self.events[case_id].append(event)
        for queue in list(self.subscribers.get(case_id, [])):
            await queue.put(event)
        await self._mirror(case, event)
        return event

    def subscribe(self, case_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.subscribers.setdefault(case_id, []).append(queue)
        return queue

    def unsubscribe(self, case_id: str, queue: asyncio.Queue) -> None:
        rows = self.subscribers.get(case_id, [])
        if queue in rows:
            rows.remove(queue)

    def snapshot(self, case_id: str) -> dict:
        case = self.cases[case_id]
        return {
            "case_id": case["case_id"],
            "scenario": case["scenario"],
            "phase": case["phase"],
            "status": case["status"],
            "next_action": case["next_action"],
            "waiting_on": case["waiting_on"],
            "patient_timeout_seconds": QUIET_TIMEOUT_SECONDS if case["scenario"] == "patient_quiet" else PATIENT_TIMEOUT_SECONDS,
            "patient": {
                "name": case["patient"]["name"],
                "address": case["patient"]["address"],
                "coverage": case["patient"]["coverage"],
            },
            "equipment": case["equipment"],
            "pcp": {
                "pcp_name": case["pcp"]["pcp_name"],
                "practice": case["pcp"]["practice"],
                "phone": case["pcp"]["phone"],
                "order_status": case["pcp"]["order_status"],
                "code": case["pcp"]["code"],
                "attempt_count": case["pcp"]["calls"],
                "detail": case["pcp"]["detail"],
            },
            "suppliers": [
                {
                    "name": row["name"],
                    "phone": row["phone"],
                    "address": row["address"],
                    "city": row["city"],
                    "distance_mi": row["distance_mi"],
                    "eligibility": row["eligibility"],
                    "eta_days": row["eta_days"],
                    "attempts": row["attempts"],
                    "handoff": row["handoff"],
                    "detail": row["detail"],
                }
                for row in case["suppliers"]
                if row["attempts"] or row["eligibility"] == "eligible"
            ],
            "selected_supplier": case["selected_supplier"],
            "patient_share": {
                "rate": 0.2,
                "medigap": False,
                "communicated": case["patient_asked"],
                "acknowledged": case["acknowledged"],
                "unreachable": case["patient_unreachable"],
                "illustrative_approved_usd": ILLUSTRATIVE_APPROVED_USD,
                "illustrative_owed_usd": ILLUSTRATIVE_OWED_USD,
                "illustrative": True,
            },
            "escalation": case["escalation"],
        }

    async def _mirror(self, case: dict, event: dict | None) -> None:
        if self.db_error:
            return
        snapshot = self.snapshot(case["case_id"])
        try:
            await asyncio.to_thread(
                db.save_case,
                case["case_id"],
                case["scenario"],
                case["phase"],
                case["status"],
                snapshot,
            )
            if event:
                await asyncio.to_thread(db.save_event, case["case_id"], event["seq"], event)
        except Exception as exc:  # noqa: BLE001
            self.db_error = str(exc)[:180]
            await self._local_only(case["case_id"], exc)

    async def _local_only(self, case_id: str, exc: Exception) -> None:
        note = {
            "seq": len(self.events[case_id]) + 1,
            "ts": now(),
            "type": "store.memory_only",
            "party": "system",
            "summary": "The case is running in memory. The database mirror is unavailable.",
        }
        self.events[case_id].append(note)
        for queue in list(self.subscribers.get(case_id, [])):
            await queue.put(note)


store = Store()
