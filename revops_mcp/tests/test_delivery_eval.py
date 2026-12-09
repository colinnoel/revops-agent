"""The delivery eval's routing check must catch mistakes, not just pass. No Salesforce needed."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "evals"))
from run_delivery_eval import check_routing, expected_routing  # noqa: E402

TEAM = {"cro": {"name": "Morgan Hale"}, "revops": {"name": "Colin Noel"}, "cs_leader": {"name": "Jordan Reyes"},
        "managers": [{"name": "Sam Ortiz"}], "reps": [{"name": "Rachel Sutton", "manager": "Sam Ortiz"},
                                                       {"name": "Marcus Lee", "manager": "Sam Ortiz"}]}


def k(rid, account, rep, band, rep_status="On Track", signals="", arr=100, this_q="yes"):
    return {"renewal_id": rid, "account": account, "rep": rep, "band": band, "rep_status": rep_status,
            "signals": signals, "prior_arr": arr, "in_scope_this_quarter": this_q, "in_scope_next_quarter": "no"}


KEY = [k("R1", "Zephyr", "Rachel Sutton", "At Risk", signals="PAST_DUE;CHAMPION_LEFT", arr=116),
       k("R2", "Evergale", "Rachel Sutton", "Watch", signals="LOW_USAGE", arr=54),
       k("R3", "Foxglove", "Marcus Lee", "Healthy", rep_status="At Risk - Delayed", arr=7),   # unsupported flag
       k("R4", "Northpass", "Marcus Lee", "Healthy", arr=50),                                 # nothing to do
       k("R5", "Later", "Marcus Lee", "At Risk", arr=999, this_q="no")]                       # out of scope


def packets(**override):
    exp = expected_routing(KEY, TEAM)
    exp.pop("_outreach_accounts")
    rows = {r: [{"demo_id": i} for i in sorted(ids)] for r, ids in exp.items()}
    rows.update(override)
    return [{"reader": r, "role": "x", "items": items} for r, items in rows.items()]


PLANS = [{"account": "Zephyr"}, {"account": "Evergale"}]


def test_expected_routing_follows_the_rules():
    exp = expected_routing(KEY, TEAM)
    assert exp["Rachel Sutton"] == {"R1", "R2"}
    assert exp["Marcus Lee"] == {"R3"}                      # flag with no evidence: still needs action
    assert exp["Sam Ortiz"] == {"R1", "R2", "R3"}
    assert exp["Jordan Reyes"] == {"R2"}                    # only CS-fixable signals
    assert exp["Morgan Hale and Colin Noel"] == {"R1"}      # out-of-scope R5 never counts
    assert exp["_outreach_accounts"] == {"Zephyr", "Evergale"}


def test_correct_routing_passes():
    assert all(ok for _, ok, _ in check_routing(packets(), PLANS, expected_routing(KEY, TEAM)))


def test_misrouted_deal_is_caught():
    bad = packets(**{"Marcus Lee": [{"demo_id": "R3"}, {"demo_id": "R1"}]})    # Rachel's deal leaks to Marcus
    fails = [d for _, ok, d in check_routing(bad, PLANS, expected_routing(KEY, TEAM)) if not ok]
    assert fails == ["missing [], extra ['R1']"]


def test_dropped_deal_and_missing_email_are_caught():
    bad = packets(**{"Rachel Sutton": [{"demo_id": "R1"}]})
    res = check_routing(bad, PLANS[:1], expected_routing(KEY, TEAM))
    assert sum(not ok for _, ok, _ in res) == 2
