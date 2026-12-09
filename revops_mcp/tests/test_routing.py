"""Routing: each reader sees exactly what they should, and nothing they shouldn't. No Salesforce needed."""
from routing import route

TEAM = {
    "cro": {"name": "Morgan Hale", "preview_channel": "to-cro-revops"},
    "revops": {"name": "Colin Noel", "preview_channel": "to-cro-revops"},
    "cs_leader": {"name": "Jordan Reyes", "preview_channel": "to-cs"},
    "managers": [{"name": "Sam Ortiz", "preview_channel": "to-sam"}, {"name": "Taylor Brooks", "preview_channel": "to-taylor"}],
    "reps": [{"name": "Rachel Sutton", "manager": "Sam Ortiz", "preview_channel": "to-rachel"},
             {"name": "Marcus Lee", "manager": "Sam Ortiz", "preview_channel": "to-marcus"},
             {"name": "Elena Fischer", "manager": "Taylor Brooks", "preview_channel": "to-elena"}],
}


def row(account, rep, band, arr, signals=(), gap=None):
    return {"account": account, "rep": rep, "band": band, "prior_arr": arr, "rep_vs_evidence": gap,
            "signals": [{"code": s, "points": 10, "detail": s} for s in signals], "owner_manager": None}


def summary():
    z = {"count": 0, "prior_arr": 0}
    return {"renewals": 0, "at_risk": z, "watch": z, "hidden_risk": z, "unsupported_flags": z}


RESULTS = {
    "this_quarter": {"summary": summary(), "renewals": [
        row("Orchard", "Elena Fischer", "At Risk", 589_500, ["LOW_USAGE", "ESCALATIONS"], "hidden_risk: ..."),
        row("Zephyr", "Rachel Sutton", "At Risk", 116_000, ["PAST_DUE", "CHAMPION_LEFT"]),
        row("Northpass", "Elena Fischer", "Healthy", 50_500),
    ]},
    "next_quarter": {"summary": summary(), "renewals": [
        row("Summit Ash", "Elena Fischer", "At Risk", 440_500, ["DOWNSELL"]),
        row("Evergale", "Marcus Lee", "Watch", 54_000, ["LOW_USAGE"]),
        row("Moonridge", "Elena Fischer", "Healthy", 267_500, [], "unsupported_flag: ..."),
        row("Foxglove", "Rachel Sutton", "Healthy", 7_500),
        row("Meridian", "Rachel Sutton", "At Risk", 35_000, ["ESCALATIONS", "STALLED"]),
    ]},
}


def packets():
    return {p["reader"]: p for p in route(RESULTS, {"items": [("NEW_AT_RISK", "x", "Evergale moved")]}, TEAM)}


def accounts(p):
    return [r["account"] for r in p["items"]]


def test_reps_see_only_their_own_deals_that_need_action():
    p = packets()
    assert accounts(p["Rachel Sutton"]) == ["Zephyr", "Meridian"]                # Foxglove is healthy: left out
    assert accounts(p["Elena Fischer"]) == ["Orchard", "Summit Ash", "Moonridge"]  # Moonridge has a ⚠️ gap: kept
    assert accounts(p["Marcus Lee"]) == ["Evergale"]
    assert all(r["rep"] == name for name in ("Rachel Sutton", "Elena Fischer", "Marcus Lee") for r in p[name]["items"])


def test_managers_see_their_team_grouped_by_rep():
    p = packets()
    assert set(p["Sam Ortiz"]["by_rep"]) == {"Rachel Sutton", "Marcus Lee"}
    assert sorted(accounts(p["Sam Ortiz"])) == ["Evergale", "Meridian", "Zephyr"]
    assert set(p["Taylor Brooks"]["by_rep"]) == {"Elena Fischer"}             # no SMB or Mid-Market deals leak in


def test_cro_revops_gets_top_3_at_risk_and_changes():
    p = packets()["Morgan Hale and Colin Noel"]
    assert accounts(p) == ["Orchard", "Summit Ash", "Zephyr"]
    assert p["changes"] == ["Evergale moved"] and set(p["totals"]) == {"This quarter", "Next quarter"}


def test_cs_leader_gets_only_cs_fixable_signals():
    p = packets()["Jordan Reyes"]
    assert sorted(accounts(p)) == ["Evergale", "Meridian", "Orchard"]
    assert all(s["code"] in {"LOW_USAGE", "ESCALATIONS"} for r in p["items"] for s in r["signals"])


def test_cro_message_is_checked_against_the_changes_too():
    from messages import check
    changes = {"items": [("NEW_AT_RISK", "x", "Evergale ($54K) moved Watch → At Risk")],
               "accounts": {"Evergale": 54_000}, "new_at_risk_arr": 54_000}
    cro = next(p for p in route(RESULTS, changes, TEAM) if p["role"] == "cro_revops")
    for r in cro["items"]:
        r["url"] = f"https://x/{r['account']}"
    links = " ".join(f"<{r['url']}|{r['account']}>" for r in cro["items"])
    good = f"$54K newly at risk: Evergale moved to At Risk. Top 3: {links}"
    res = {n: ok for n, ok, _ in check(good, cro, ["Orchard", "Summit Ash", "Zephyr", "Evergale", "Meridian"], set())}
    assert all(res.values()), res
    silent = check(f"Top 3: {links}", cro, ["Evergale"], set())          # change not mentioned: caught
    assert not dict((n, ok) for n, ok, _ in silent)["mentions every renewal routed to this reader"]


def test_made_up_links_are_caught():
    from messages import check
    changes = {"items": [("NEW_AT_RISK", "x", "Evergale moved")], "accounts": {"Evergale": 54_000}, "new_at_risk_arr": 54_000}
    for q in RESULTS.values():
        for r in q["renewals"]:
            r["url"] = f"https://x/{r['account']}"
    cro = next(p for p in route(RESULTS, changes, TEAM) if p["role"] == "cro_revops")
    links = " ".join(f"<{r['url']}|{r['account']}>" for r in cro["items"])
    ok = dict((n, ok) for n, ok, _ in check(f"<https://x/Evergale|Evergale> moved. {links}", cro, [], set()))
    bad = dict((n, ok) for n, ok, _ in check(f"<https://x|Evergale> moved. {links}", cro, [], set()))
    assert ok["no made-up links"] and not bad["no made-up links"]


def test_cro_message_must_link_on_track_examples():
    from messages import check
    res = {q: dict(v) for q, v in RESULTS.items()}
    good_row = {"account": "Goodco", "prior_arr": 100_000, "renewal_date": "2027-01-10", "rep": "Rachel Sutton",
                "url": "https://x/Goodco", "strengths": [{"code": "HIGH_USAGE", "detail": "92% of licenses in use"}]}
    res["next_quarter"]["on_track"] = [good_row]
    cro = next(p for p in route(res, {}, TEAM) if p["role"] == "cro_revops")
    assert [r["account"] for r in cro["on_track"]] == ["Goodco"]
    for r in cro["items"]:
        r["url"] = f"https://x/{r['account']}"
    links = " ".join(f"<{r['url']}|{r['account']}>" for r in cro["items"])
    ok = dict((n, ok) for n, ok, _ in check(f"{links}\n🟢 <https://x/Goodco|Goodco> · $100K · 92% of licenses in use",
                                              cro, [], set()))
    assert all(ok.values()), ok
    missing = dict((n, ok) for n, ok, _ in check(links, cro, [], set()))
    assert not missing["mentions every renewal routed to this reader"]
