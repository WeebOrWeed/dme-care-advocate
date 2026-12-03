"""LangGraph is the procedure. Nodes call the phone tool; edges decide who is next."""

from __future__ import annotations

import asyncio

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from typing_extensions import TypedDict

from app.calls import place_call
from app.policy import (
    DAY_SECONDS,
    PATIENT_TIMEOUT_SECONDS,
    QUIET_TIMEOUT_SECONDS,
    apply_resume,
    eligible_suppliers,
    escalation_reason,
    handoff_candidate,
    next_step,
    pcp_script,
    plant_availability,
    plant_handoff,
    plant_watch,
    recommended_action,
)
from app.store import store

AVAIL_SCHEMA = '{"reached": bool, "accepting_new_medicare": bool, "in_stock_k0001": bool, "eta_days": int|null, "detail": str, "confidence": number}'
PCP_SCHEMA = '{"order_status": "not_received|in_progress|signed|signed_wrong_code", "code": str|null, "detail": str, "confidence": number}'
HAND_SCHEMA = '{"result": "confirmed|declined|no_answer", "detail": str, "confidence": number}'
WATCH_SCHEMA = '{"result": "delivered|pending|no_answer", "detail": str, "confidence": number}'


class GraphState(TypedDict, total=False):
    case_id: str
    n: int
    stop: bool


def _low(parsed: dict) -> bool:
    try:
        return float(parsed.get("confidence", 0)) < 0.45
    except (TypeError, ValueError):
        return True


def _kind_from_availability(parsed: dict) -> str:
    if _low(parsed) or not parsed.get("reached", True):
        return "no_answer"
    if parsed.get("accepting_new_medicare") and parsed.get("in_stock_k0001") and parsed.get("eta_days") is not None:
        return "eligible"
    return "ineligible"


async def _record_disagreement(case_id: str, party: str, planted_kind: str, actual_kind: str) -> None:
    if planted_kind != actual_kind:
        await store.emit(
            case_id,
            "call.disagreement",
            party,
            f"The transcript parsed as {actual_kind}. The planted outcome was {planted_kind}. The graph follows the transcript.",
            planted=planted_kind,
            extracted=actual_kind,
        )


async def do_rank(case: dict) -> None:
    case["phase"] = "coordinate"
    case["next_action"] = "Call the PCP and the nearest suppliers"
    nearest = ", ".join(f"{row['name']} ({row['distance_mi']} mi)" for row in case["suppliers"][:3])
    await store.emit(case["case_id"], "suppliers.ranked", "directory", f"Chicago suppliers first, then by distance. Nearest: {nearest}.")


async def do_pcp(case: dict) -> None:
    pcp = case["pcp"]
    if pcp.get("wait"):
        await store.emit(case["case_id"], "pcp.order_updated", pcp["practice"], "Waiting. Modeled as the next business day.", modeled_delay="next business day")
        await asyncio.sleep(DAY_SECONDS)
        pcp["wait"] = False
    override = (case.get("resume") or {}).pop("pcp_override", None) if case.get("resume") else None
    if override:
        planted = override
        case["resume"] = None
    else:
        script = pcp_script(case["scenario"])
        planted = script[min(pcp["calls"], len(script) - 1)]
    transcript, parsed = await place_call(
        pcp["practice"],
        "Ask whether the written order for a standard manual wheelchair, K0001, has been signed.",
        planted,
        PCP_SCHEMA,
    )
    if _low(parsed):
        status, code = "not_received", None
        kind = "no_answer"
    else:
        status = parsed.get("order_status") or "in_progress"
        if status not in {"not_received", "in_progress", "signed", "signed_wrong_code"}:
            status = "in_progress"
        code = parsed.get("code")
        kind = status
    if status == "signed" and code not in {None, "K0001"}:
        status = "signed_wrong_code"
    if status == "signed_wrong_code" and pcp["calls"] >= 1:
        pcp["corrections"] += 1
    pcp["calls"] += 1
    pcp["order_status"] = status
    pcp["code"] = "K0001" if status == "signed" else code
    pcp["detail"] = parsed.get("detail") or planted.get("detail") or ""
    if status in {"not_received", "in_progress"}:
        pcp["wait"] = True
    case["flip"] = "supplier"
    case["next_action"] = f"PCP order is {status}"
    await _record_disagreement(case["case_id"], pcp["practice"], planted.get("order_status", "in_progress"), kind)
    await store.emit(
        case["case_id"],
        "call.completed",
        pcp["practice"],
        pcp["detail"] or status,
        objective="pcp",
        transcript=transcript,
        extracted={"order_status": status, "code": pcp["code"]},
    )
    await store.emit(case["case_id"], "pcp.order_updated", pcp["practice"], f"Written order: {status}.", order_status=status, code=pcp["code"])


async def do_supplier(case: dict) -> None:
    row = next(item for item in case["suppliers"] if not item["resolved"] and (item["attempts"] == 0 or (item["last_result"] == "no_answer" and item["attempts"] < 2)))
    if row["attempts"] > 0 and row.get("wait"):
        await store.emit(case["case_id"], "supplier.retry_scheduled", row["name"], "Calling back. Modeled as the next business day.", modeled_delay="next business day")
        await asyncio.sleep(DAY_SECONDS)
        row["wait"] = False
    override = (case.get("resume") or {}).pop("supplier_override", None) if case.get("resume") else None
    if override == "eligible":
        planted = {"kind": "eligible", "accepting_new_medicare": True, "in_stock_k0001": True, "eta_days": 4, "detail": "A coordinator confirmed they can deliver a K0001 in 4 days."}
        case["resume"] = None
    else:
        planted = plant_availability(case["scenario"], case["availability_calls"])
    case["availability_calls"] += 1
    transcript, parsed = await place_call(
        row["name"],
        "Ask if they take new Medicare patients, have a standard manual wheelchair K0001, and how soon they can deliver.",
        planted,
        AVAIL_SCHEMA,
    )
    kind = _kind_from_availability(parsed)
    planted_kind = planted.get("kind")
    row["attempts"] += 1
    row["detail"] = parsed.get("detail") or planted.get("detail") or ""
    if kind == "no_answer":
        row["last_result"] = "no_answer"
        row["eligibility"] = "no_answer"
        if row["attempts"] < 2:
            row["wait"] = True
            event_type = "supplier.retry_scheduled"
            summary = f"No answer at {row['name']}. One callback is scheduled."
        else:
            row["resolved"] = True
            event_type = "supplier.ineligible"
            summary = f"No answer twice at {row['name']}."
    elif kind == "eligible":
        row["resolved"] = True
        row["last_result"] = "eligible"
        row["eligibility"] = "eligible"
        row["accepting_new_medicare"] = True
        row["in_stock_k0001"] = True
        row["eta_days"] = parsed.get("eta_days") if parsed.get("eta_days") is not None else planted.get("eta_days")
        event_type = "supplier.eligible"
        eta = row["eta_days"]
        eta_label = "1 day" if eta == 1 else f"{eta} days"
        summary = f"{row['name']} can deliver K0001 in {eta_label}."
    else:
        row["resolved"] = True
        row["last_result"] = "ineligible"
        row["eligibility"] = "ineligible"
        row["accepting_new_medicare"] = bool(parsed.get("accepting_new_medicare"))
        row["in_stock_k0001"] = bool(parsed.get("in_stock_k0001"))
        event_type = "supplier.ineligible"
        summary = row["detail"] or f"{row['name']} cannot serve this order."
    case["flip"] = "pcp"
    case["next_action"] = summary
    await _record_disagreement(case["case_id"], row["name"], planted_kind, kind)
    await store.emit(case["case_id"], "call.completed", row["name"], summary, objective="availability", transcript=transcript, extracted={"kind": kind, "eta_days": row["eta_days"]})
    await store.emit(case["case_id"], event_type, row["name"], summary)
    try:
        from app import db

        if db.enabled():
            await asyncio.to_thread(db.save_attempt, case["case_id"], row["name"], {"kind": kind, "eta_days": row["eta_days"], "detail": row["detail"]})
    except Exception:
        pass


async def do_handoff(case: dict) -> None:
    row = handoff_candidate(case["suppliers"])
    if row is None:
        case["escalate_as"] = "suppliers_exhausted" if not eligible_suppliers(case["suppliers"]) else "supplier_silent"
        case["phase"] = "escalate"
        return
    planted = plant_handoff(case["scenario"], case["handoff_calls"])
    case["handoff_calls"] += 1
    transcript, parsed = await place_call(
        row["name"],
        "Reconfirm Medicare, K0001 in stock, and the delivery window, then hand off the signed order.",
        planted,
        HAND_SCHEMA,
    )
    result = "no_answer" if _low(parsed) else (parsed.get("result") or "no_answer")
    await _record_disagreement(case["case_id"], row["name"], planted["result"], result)
    await store.emit(case["case_id"], "call.completed", row["name"], parsed.get("detail") or result, objective="handoff", transcript=transcript, extracted={"result": result})
    if result == "confirmed":
        row["handoff"] = "confirmed"
        case["selected_supplier"] = row["name"]
        case["watch_chase"] = 0
        case["next_action"] = f"Handoff confirmed with {row['name']}"
        await store.emit(case["case_id"], "handoff.confirmed", row["name"], f"{row['name']} reconfirmed K0001 and accepted delivery.", eta_days=row["eta_days"])
        if not case["patient_asked"]:
            case["phase"] = "await_patient"
            case["patient_asked"] = True
            case["waiting_on"] = "patient"
            case["status"] = "waiting_patient"
            when = "1 day" if row["eta_days"] == 1 else f"{row['eta_days']} days"
            await store.emit(
                case["case_id"],
                "patient.notified",
                "Eleanor Martinez",
                f"{row['name']} can deliver in {when}. The supplier bills Medicare. She owes about 20% because she has no Medigap.",
            )
        else:
            case["phase"] = "watch"
    else:
        row["handoff"] = "dropped"
        case["phase"] = "handoff"
        case["next_action"] = f"{row['name']} did not accept the handoff"
        await store.emit(case["case_id"], "supplier.silent", row["name"], f"{row['name']} did not confirm the handoff.")


async def do_watch(case: dict) -> None:
    name = case["selected_supplier"]
    row = next(item for item in case["suppliers"] if item["name"] == name)
    override = (case.get("resume") or {}).pop("watch_override", None) if case.get("resume") else None
    if override == "delivered":
        planted = {"result": "delivered", "detail": "The coordinator confirmed the wheelchair was delivered."}
        case["resume"] = None
    else:
        planted = plant_watch(case["scenario"], case["watch_chase"])
    transcript, parsed = await place_call(
        name,
        "Confirm whether the wheelchair has been delivered.",
        planted,
        WATCH_SCHEMA,
    )
    result = "no_answer" if _low(parsed) else (parsed.get("result") or "no_answer")
    await _record_disagreement(case["case_id"], name, planted["result"], result)
    await store.emit(case["case_id"], "call.completed", name, parsed.get("detail") or result, objective="delivery", transcript=transcript, extracted={"result": result})
    if result == "delivered":
        case["status"] = "delivered"
        case["phase"] = "delivered"
        case["next_action"] = "Delivered"
        await store.emit(case["case_id"], "case.delivered", name, "The wheelchair was delivered. Eleanor owes about 20% of the Medicare-approved amount. The figure on screen is illustrative.")
        return
    if case["watch_chase"] == 0:
        case["watch_chase"] = 1
        case["phase"] = "watch"
        case["next_action"] = f"Chase {name}"
        await store.emit(case["case_id"], "supplier.silent", name, f"{name} has not confirmed delivery. One chase call, modeled as the next business day.", modeled_delay="next business day")
        await asyncio.sleep(DAY_SECONDS)
        return
    row["handoff"] = "dropped"
    case["silent_streak"] += 1
    case["watch_chase"] = 0
    case["selected_supplier"] = None
    nxt = handoff_candidate(case["suppliers"])
    if nxt is None:
        case["escalate_as"] = "supplier_silent"
        case["phase"] = "escalate"
    else:
        case["phase"] = "handoff"
    case["next_action"] = f"{name} went silent after accepting"
    await store.emit(case["case_id"], "supplier.silent", name, f"{name} accepted and then went silent. Moving on.")


def _packet(case: dict) -> dict:
    reason = escalation_reason(case) or "written_order_missing"
    pcp = case["pcp"]
    ready = [row["name"] for row in eligible_suppliers(case["suppliers"])]
    return {
        "reason": reason,
        "attempts": f"PCP calls: {pcp['calls']}, order {pcp['order_status']}. Suppliers reached: {sum(1 for row in case['suppliers'] if row['attempts'])}.",
        "already_true": f"Order status is {pcp['order_status']}. Eligible suppliers: {', '.join(ready) or 'none'}.",
        "recommended_action": recommended_action(reason),
    }


async def tick(state: GraphState) -> GraphState:
    case = store.get(state["case_id"])
    step = next_step(case)
    if step == "end":
        return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": True}
    if step == "escalate":
        if not case.get("escalation"):
            case["escalation"] = _packet(case)
            case["phase"] = "escalate"
            case["waiting_on"] = "human"
            case["status"] = "waiting_human"
            case["next_action"] = case["escalation"]["recommended_action"]
            await store.emit(case["case_id"], "escalation.opened", "coordinator", case["escalation"]["recommended_action"], escalation=case["escalation"])
        return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": False}
    if step == "patient":
        return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": False}
    try:
        if case.get("reset"):
            return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": True}
        if step == "rank":
            await do_rank(case)
        elif step == "pcp":
            await do_pcp(case)
        elif step == "supplier":
            await do_supplier(case)
        elif step == "handoff":
            await do_handoff(case)
        elif step == "watch":
            await do_watch(case)
    except Exception as exc:
        if case.get("reset"):
            return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": True}
        case["escalate_as"] = "model_unavailable"
        case["phase"] = "escalate"
        case["next_action"] = "The phone mock failed"
        await store.emit(case["case_id"], "call.failed", "model", "The call could not be completed, so the case is waiting for a person.")
        _ = exc
    if case.get("reset"):
        return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": True}
    reason = escalation_reason(case)
    if reason and case["phase"] in {"coordinate", "handoff"} and step not in {"handoff", "watch"}:
        case["phase"] = "escalate"
    return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": False}


async def patient_node(state: GraphState) -> GraphState:
    case = store.get(state["case_id"])
    case["waiting_on"] = "patient"
    case["status"] = "waiting_patient"
    decision = interrupt({"kind": "patient"})
    case["waiting_on"] = None
    case["patient_answered"] = True
    case["status"] = "running"
    action = (decision or {}).get("action")
    message = (decision or {}).get("message") or ""
    if action == "cancel":
        case["status"] = "cancelled"
        case["phase"] = "cancelled"
        case["next_action"] = "Cancelled"
        if case.get("selected_supplier"):
            await store.emit(case["case_id"], "supplier.released", case["selected_supplier"], "Supplier released because Eleanor cancelled.")
        await store.emit(case["case_id"], "case.cancelled", "Eleanor Martinez", message or "Eleanor cancelled the case.")
    else:
        case["phase"] = "watch"
        case["next_action"] = "Confirm delivery"
        if action == "timeout":
            case["patient_unreachable"] = True
            await store.emit(case["case_id"], "patient.unreachable", "Eleanor Martinez", "No answer. The wheelchair keeps moving. A person should confirm she understands the 20%.")
        else:
            await store.emit(case["case_id"], "patient.responded", "Eleanor Martinez", message or "Eleanor will continue.")
    return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": case["status"] == "cancelled"}


async def human_node(state: GraphState) -> GraphState:
    case = store.get(state["case_id"])
    case["waiting_on"] = "human"
    case["status"] = "waiting_human"
    decision = interrupt({"kind": "human"})
    case["waiting_on"] = None
    case["human_answered"] = True
    case["status"] = "running"
    action = (decision or {}).get("action")
    note = (decision or {}).get("note") or ""
    if action == "cancel":
        case["status"] = "cancelled"
        case["phase"] = "cancelled"
        case["next_action"] = "Cancelled"
        await store.emit(case["case_id"], "case.cancelled", "coordinator", note or "The coordinator cancelled the case.")
        return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": True}
    reason = (case.get("escalation") or {}).get("reason")
    case["resume"] = apply_resume(case["scenario"], reason)
    case["escalation"] = None
    case["escalate_as"] = None
    case["human_answered"] = False
    if reason == "supplier_silent":
        case["silent_streak"] = 0
        case["phase"] = "watch"
        case["watch_chase"] = 1
    elif reason == "suppliers_exhausted":
        for row in case["suppliers"]:
            if not row["chicago"]:
                row["resolved"] = False
                row["eligibility"] = "not_called"
                row["attempts"] = 0
                row["handoff"] = None
                break
        case["phase"] = "coordinate"
    else:
        case["pcp"]["calls"] = max(0, case["pcp"]["calls"] - 0)
        case["phase"] = "coordinate"
    case["next_action"] = note or "Coordinator resumed the case"
    await store.emit(case["case_id"], "pcp.order_updated", "coordinator", note or "The coordinator resumed the case.")
    return {"case_id": state["case_id"], "n": state.get("n", 0) + 1, "stop": False}


def after_tick(state: GraphState) -> str:
    if state.get("stop"):
        return "end"
    case = store.get(state["case_id"])
    if case["status"] in {"delivered", "cancelled"}:
        return "end"
    if case["phase"] == "await_patient":
        return "patient"
    if case["phase"] == "escalate":
        return "human" if case.get("escalation") else "tick"
    return "tick"


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("tick", tick)
    graph.add_node("patient", patient_node)
    graph.add_node("human", human_node)
    graph.add_edge(START, "tick")
    graph.add_conditional_edges("tick", after_tick, {"tick": "tick", "patient": "patient", "human": "human", "end": END})
    graph.add_edge("patient", "tick")
    graph.add_edge("human", "tick")
    return graph.compile(checkpointer=MemorySaver())


engine = build_graph()


def _interrupt_payload(snapshot) -> dict | None:
    interrupts = list(getattr(snapshot, "interrupts", None) or [])
    if not interrupts:
        for task in getattr(snapshot, "tasks", ()) or ():
            interrupts.extend(getattr(task, "interrupts", ()) or ())
    if not interrupts:
        return None
    value = interrupts[0].value
    return value if isinstance(value, dict) else {"kind": "human"}


async def _arm_patient_timeout(case_id: str, config: dict) -> None:
    case = store.get(case_id)
    seconds = QUIET_TIMEOUT_SECONDS if case["scenario"] == "patient_quiet" else PATIENT_TIMEOUT_SECONDS
    try:
        await asyncio.sleep(seconds)
    except asyncio.CancelledError:
        return
    async with store.lock(case_id):
        if store.get(case_id).get("waiting_on") != "patient":
            return
        await engine.ainvoke(Command(resume={"action": "timeout"}), config)
        await _settle(case_id, config)


async def _settle(case_id: str, config: dict) -> None:
    snapshot = await engine.aget_state(config)
    payload = _interrupt_payload(snapshot)
    if not payload:
        return
    if payload.get("kind") == "patient" and case_id not in store.timeouts:
        store.timeouts[case_id] = asyncio.create_task(_arm_patient_timeout(case_id, config))


async def run_case(case_id: str) -> None:
    config = {"configurable": {"thread_id": case_id}}
    try:
        await store.emit(case_id, "case.started", "Eleanor Martinez", "Intake is already on file. The graph is working the wheelchair case.")
        await engine.ainvoke({"case_id": case_id, "n": 0, "stop": False}, config)
        await _settle(case_id, config)
    except asyncio.CancelledError:
        return


async def reset_case(case_id: str) -> None:
    case = store.get(case_id)
    case["reset"] = True
    case["status"] = "cancelled"
    case["phase"] = "cancelled"
    case["waiting_on"] = None
    case["next_action"] = "Reset"
    timeout = store.timeouts.pop(case_id, None)
    if timeout:
        timeout.cancel()
    task = store.tasks.get(case_id)
    if task and not task.done():
        task.cancel()
    await store.emit(case_id, "case.reset", "Eleanor Martinez", "The case was reset.")


async def resume(case_id: str, decision: dict) -> None:
    async with store.lock(case_id):
        timeout = store.timeouts.pop(case_id, None)
        if timeout:
            timeout.cancel()
        if not store.get(case_id).get("waiting_on"):
            return
        config = {"configurable": {"thread_id": case_id}}
        for _ in range(20):
            snapshot = await engine.aget_state(config)
            if _interrupt_payload(snapshot):
                break
            await asyncio.sleep(0.25)
        await engine.ainvoke(Command(resume=decision), config)
        await _settle(case_id, config)
