from app.policy import escalation_reason, miles, next_step, pending_supplier, rank_suppliers


def _case(**overrides):
    suppliers = rank_suppliers()
    base = {
        "scenario": "happy",
        "status": "running",
        "phase": "coordinate",
        "waiting_on": None,
        "silent_streak": 0,
        "flip": "pcp",
        "pcp": {"order_status": "not_received", "code": None, "calls": 0, "corrections": 0, "wait": False},
        "suppliers": suppliers,
    }
    base.update(overrides)
    return base


def test_chicago_ranks_ahead_of_suburbs():
    ranked = rank_suppliers()
    cities = [row["city"] for row in ranked]
    assert cities[:10] == ["Chicago"] * 10
    assert set(cities[10:]) == {"Niles", "Evanston"}
    assert ranked[0]["distance_mi"] < ranked[1]["distance_mi"] or ranked[0]["city"] == "Chicago"


def test_closest_is_northside():
    ranked = rank_suppliers()
    assert ranked[0]["name"] == "Northside CarePlus Equipment"
    assert miles(41.9686, -87.6794, 41.9764, -87.6680) < 2


def test_handoff_waits_for_signed_order_and_a_supplier():
    case = _case()
    case["suppliers"][0]["eligibility"] = "eligible"
    case["suppliers"][0]["resolved"] = True
    case["suppliers"][0]["eta_days"] = 1
    assert next_step(case) == "pcp"
    case["pcp"]["order_status"] = "signed"
    case["pcp"]["code"] = "K0001"
    assert next_step(case) == "handoff"


def test_wrong_code_escalates_after_one_correction():
    case = _case(scenario="wrong_code")
    case["pcp"].update({"order_status": "signed_wrong_code", "code": "K0006", "calls": 2, "corrections": 1})
    assert escalation_reason(case) == "written_order_wrong_code"
    assert next_step(case) == "escalate"


def test_retry_is_still_pending_until_the_second_no_answer():
    case = _case()
    supplier = case["suppliers"][0]
    supplier["attempts"] = 1
    supplier["last_result"] = "no_answer"
    assert pending_supplier(case["suppliers"])["name"] == supplier["name"]
    supplier["attempts"] = 2
    supplier["resolved"] = True
    assert pending_supplier(case["suppliers"])["name"] != supplier["name"]
