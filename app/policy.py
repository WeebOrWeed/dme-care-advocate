"""Deterministic case policy. The model never chooses the next party."""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

from app.fixture import PATIENT, SUPPLIERS

DAY_SECONDS = 0.5
PATIENT_TIMEOUT_SECONDS = 8
QUIET_TIMEOUT_SECONDS = 3


def miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.8
    p1, l1, p2, l2 = map(radians, (lat1, lon1, lat2, lon2))
    h = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin((l2 - l1) / 2) ** 2
    return round(2 * radius * asin(sqrt(h)), 1)


def rank_suppliers() -> list[dict]:
    ranked = []
    for raw in SUPPLIERS:
        row = {
            "name": raw["name"],
            "phone": raw["phone"],
            "address": raw["address"],
            "city": raw["city"],
            "chicago": raw["city"] == "Chicago",
            "distance_mi": miles(PATIENT["lat"], PATIENT["lon"], raw["lat"], raw["lon"]),
            "attempts": 0,
            "resolved": False,
            "last_result": None,
            "accepting_new_medicare": None,
            "in_stock_k0001": None,
            "eta_days": None,
            "eligibility": "not_called",
            "handoff": None,
            "detail": "",
        }
        ranked.append(row)
    ranked.sort(key=lambda row: (0 if row["chicago"] else 1, row["distance_mi"]))
    return ranked


def pcp_script(scenario: str) -> list[dict]:
    signed = {"order_status": "signed", "code": "K0001", "detail": "Written order is on file for a standard manual wheelchair, K0001."}
    progress = {"order_status": "in_progress", "code": None, "detail": "The visit is in the chart. The written order is not signed yet."}
    missing = {"order_status": "not_received", "code": None, "detail": "The office does not have a written-order request."}
    wrong = {"order_status": "signed_wrong_code", "code": "K0006", "detail": "A heavy-duty wheelchair was signed, code K0006, not the standard manual chair."}
    if scenario == "wrong_code":
        return [wrong, wrong]
    if scenario == "order_lost":
        return [missing, missing, progress, progress]
    if scenario == "supplier_silent":
        return [signed]
    if scenario in {"suppliers_exhausted"}:
        return [progress, signed]
    return [progress, signed]


def plant_availability(scenario: str, call_index: int) -> dict:
    if scenario == "suppliers_exhausted":
        if call_index % 2 == 0:
            return {"kind": "ineligible", "accepting_new_medicare": False, "in_stock_k0001": True, "eta_days": None, "detail": "Enrolled, but not taking new Medicare patients."}
        return {"kind": "ineligible", "accepting_new_medicare": True, "in_stock_k0001": False, "eta_days": None, "detail": "No standard manual wheelchair, K0001, in stock."}
    if scenario == "supplier_silent":
        etas = [2, 5]
        eta = etas[min(call_index, len(etas) - 1)]
        return {"kind": "eligible", "accepting_new_medicare": True, "in_stock_k0001": True, "eta_days": eta, "detail": f"Can deliver a K0001 in {eta} days."}
    # happy, patient_quiet, wrong_code, order_lost
    script = [
        {"kind": "no_answer", "detail": "The phone rang and nobody picked up."},
        {"kind": "eligible", "accepting_new_medicare": True, "in_stock_k0001": True, "eta_days": 3, "detail": "They can deliver a K0001 in 3 days and are taking new Medicare patients."},
        {"kind": "eligible", "accepting_new_medicare": True, "in_stock_k0001": True, "eta_days": 1, "detail": "They can deliver a K0001 tomorrow and are taking new Medicare patients."},
    ]
    planted = script[min(call_index, len(script) - 1)]
    return dict(planted)


def plant_handoff(scenario: str, handoff_index: int) -> dict:
    if scenario == "supplier_silent":
        return {"result": "confirmed", "detail": "They confirmed stock, Medicare, and the delivery window."}
    return {"result": "confirmed", "detail": "They reconfirmed K0001 in stock and accepted the handoff."}


def plant_watch(scenario: str, chase: int) -> dict:
    if scenario == "supplier_silent":
        if chase == 0:
            return {"result": "no_answer", "detail": "Nobody answered the delivery confirmation call."}
        return {"result": "no_answer", "detail": "The chase call also went unanswered."}
    return {"result": "delivered", "detail": "The wheelchair was delivered."}


def apply_resume(scenario: str, reason: str) -> dict:
    """What a coordinator resume changes. The graph reads this and continues."""
    if reason == "written_order_missing":
        return {"pcp_override": {"order_status": "signed", "code": "K0001", "detail": "The office signed K0001 after the coordinator called."}}
    if reason == "written_order_wrong_code":
        return {"pcp_override": {"order_status": "signed", "code": "K0001", "detail": "The office reissued the order as K0001."}}
    if reason == "suppliers_exhausted":
        return {"supplier_override": "eligible"}
    if reason == "supplier_silent":
        return {"watch_override": "delivered"}
    return {}


def pending_supplier(suppliers: list[dict]) -> dict | None:
    for row in suppliers:
        if row["resolved"]:
            continue
        if row["attempts"] == 0 or (row["last_result"] == "no_answer" and row["attempts"] < 2):
            return row
    return None


def eligible_suppliers(suppliers: list[dict]) -> list[dict]:
    rows = [row for row in suppliers if row["eligibility"] == "eligible" and row["handoff"] != "dropped"]
    return sorted(rows, key=lambda row: (row["eta_days"] is None, row["eta_days"] or 99, row["distance_mi"]))


def handoff_candidate(suppliers: list[dict]) -> dict | None:
    for row in eligible_suppliers(suppliers):
        if row["handoff"] in {None, "pending"}:
            return row
    return None


def pcp_done(pcp: dict, script: list[dict]) -> bool:
    if pcp["order_status"] == "signed" and pcp.get("code") == "K0001":
        return True
    if pcp["order_status"] == "signed_wrong_code" and pcp["corrections"] >= 1:
        return True
    return pcp["calls"] >= len(script) and pcp["order_status"] != "signed"


def escalation_reason(case: dict) -> str | None:
    if case.get("escalate_as"):
        return case["escalate_as"]
    pcp = case["pcp"]
    suppliers = case["suppliers"]
    order_ready = pcp["order_status"] == "signed" and pcp.get("code") == "K0001"
    if pcp["order_status"] == "signed_wrong_code" and pcp["corrections"] >= 1:
        return "written_order_wrong_code"
    script = pcp_script(case["scenario"])
    if pcp["calls"] >= len(script) and not order_ready:
        return "written_order_missing"
    if suppliers and all(row["resolved"] for row in suppliers) and not eligible_suppliers(suppliers):
        return "suppliers_exhausted"
    if case.get("silent_streak", 0) >= 2 and handoff_candidate(suppliers) is None:
        return "supplier_silent"
    return None


def recommended_action(reason: str) -> str:
    return {
        "written_order_missing": "A person calls Sunrise Family Medicine. Suppliers already found can stay warm.",
        "written_order_wrong_code": "Ask Dr. Chen to reissue the order as K0001. Do not schedule delivery.",
        "suppliers_exhausted": "A person widens the search past this directory.",
        "supplier_silent": "A person takes the supplier relationship and tells Eleanor the first supplier dropped.",
        "model_unavailable": "The phone mock failed. A person can retry once the model answers.",
    }.get(reason, "A person reviews the case.")


def next_step(case: dict) -> str:
    """One graph edge. Names a node, never an open-ended tool choice."""
    if case["status"] in {"delivered", "cancelled"}:
        return "end"
    if case.get("waiting_on"):
        return "end"
    if case["phase"] == "escalate":
        return "escalate"
    reason = escalation_reason(case)
    if reason and case["phase"] not in {"handoff", "watch", "await_patient"}:
        return "escalate"

    phase = case["phase"]
    if phase == "rank":
        return "rank"
    if phase == "coordinate":
        pcp = case["pcp"]
        script = pcp_script(case["scenario"])
        supplier = pending_supplier(case["suppliers"])
        eligible_count = len(eligible_suppliers(case["suppliers"]))
        order_ready = pcp["order_status"] == "signed" and pcp.get("code") == "K0001"
        if order_ready and eligible_count:
            return "handoff"
        need_pcp = not pcp_done(pcp, script)
        need_supplier = eligible_count < 2 and supplier is not None
        supplier_waiting = bool(supplier and supplier["attempts"] > 0 and supplier.get("wait"))
        if need_supplier and (not need_pcp or pcp.get("wait") or (case.get("flip") == "supplier" and not supplier_waiting)):
            return "supplier"
        if need_pcp:
            return "pcp"
        if need_supplier:
            return "supplier"
        return "escalate"
    if phase == "handoff":
        return "handoff"
    if phase == "await_patient":
        return "patient"
    if phase == "watch":
        return "watch"
    if phase == "escalate":
        return "escalate"
    return "end"
