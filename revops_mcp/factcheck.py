"""Builds the 'truth' the grader checks an answer against, from the tools and Salesforce.

Used to fact-check live briefs, where there's no answer key. The eval uses the same
'is this number real?' sets, but takes each deal's risk level from the independent answer key.
"""
from salesforce import Salesforce, soql_ids


def known_facts(sf: Salesforce, all_open: dict, period_result: dict) -> dict:
    """Every $, %, case number, Salesforce Id and account an honest answer could mention."""
    rows = all_open["renewals"]
    acc_ids = sorted({r["account_id"] for r in rows})
    money = {0.0}
    pcts = set()
    for r in rows:
        p, a = r["prior_arr"] or 0, r["expected_amount"] or 0
        money |= {p, a, abs(p - a)}
        if p:
            pcts.add(abs(a - p) / p * 100)
    s = period_result["summary"]
    for key in ("at_risk", "watch", "healthy", "hidden_risk", "unsupported_flags"):
        money.add(s[key]["prior_arr"])
    period_rows = period_result["renewals"]
    for band in ("At Risk", "Watch", "Healthy"):
        money.add(sum(r["expected_amount"] or 0 for r in period_rows if r["band"] == band))
    money |= {sum(r["prior_arr"] or 0 for r in period_rows), sum(r["expected_amount"] or 0 for r in period_rows)}
    if acc_ids:
        for a in sf.query(f"SELECT License_Utilization_30d__c, License_Utilization_90d__c, License_Utilization_180d__c "
                          f"FROM Account WHERE Id IN {soql_ids(acc_ids)}"):
            pcts |= {v for k, v in a.items() if k.startswith("License_Utilization") and v is not None}
        cases = {c["CaseNumber"] for c in sf.query(f"SELECT CaseNumber FROM Case WHERE AccountId IN {soql_ids(acc_ids)}")}
        ids = {o["Id"] for o in sf.query(f"SELECT Id FROM Opportunity WHERE AccountId IN {soql_ids(acc_ids)}")}
    else:
        cases, ids = set(), set()
    return {
        "all_accounts": sorted({r["account"] for r in rows}),
        "known_money": money, "known_percents": pcts, "known_cases": cases,
        "known_opp_ids": ids | {i[:15] for i in ids},
    }


def truth_from_tools(sf: Salesforce, all_open: dict, period_result: dict) -> dict:
    """Truth for grading a live answer about one period: risk levels as the tools scored them."""
    records = [{
        "account": r["account"], "band": r["band"], "disagreement": bool(r["rep_vs_evidence"]),
        "on_track": r["on_track_pick"],
        "prior_arr": r["prior_arr"] or 0, "amount": r["expected_amount"] or 0, "salesforce_id": r["salesforce_id"],
    } for r in period_result["renewals"]]
    return {"records": records, "at_risk_total": period_result["summary"]["at_risk"]["prior_arr"],
            **known_facts(sf, all_open, period_result)}
