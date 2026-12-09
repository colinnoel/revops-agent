"""What changed since the last brief, computed in code (never guessed by the model).

A snapshot is the scored renewals for this quarter and next, keyed by Salesforce Id.
Comparing two snapshots gives the changes a sales leader cares about, most important first.
"""
BAND_RANK = {"Healthy": 0, "Watch": 1, "At Risk": 2}


def snapshot(*assessments) -> dict:
    """Combine assess_renewals() results (e.g. this quarter + next quarter) into {salesforce_id: facts}."""
    snap = {}
    for res in assessments:
        for r in res["renewals"]:
            snap[r["salesforce_id"]] = {
                "account": r["account"], "band": r["band"], "score": r["score"], "prior_arr": r["prior_arr"] or 0,
                "renewal_date": r["renewal_date"], "signals": sorted(s["code"] for s in r["signals"]),
            }
    return snap


def money(x) -> str:
    return f"${x / 1e6:.2f}M" if x >= 1e6 else f"${x / 1e3:,.1f}K".replace(".0K", "K")


def diff(prev: dict | None, curr: dict) -> dict:
    """Changes from prev to curr. prev=None means this is the first brief (baseline)."""
    if prev is None:
        return {"baseline": True, "items": [], "new_at_risk_arr": 0, "accounts": {}}
    items = []
    for sid, c in curr.items():
        p = prev.get(sid)
        if p is None:
            if c["band"] != "Healthy":
                items.append(("NEW_IN_WINDOW", sid, f"{c['account']} ({money(c['prior_arr'])}, renews "
                              f"{c['renewal_date']}) is now in the window and scores {c['band']}"))
            continue
        new_signals = [s for s in c["signals"] if s not in p["signals"]]
        if BAND_RANK[c["band"]] > BAND_RANK[p["band"]]:
            kind = "NEW_AT_RISK" if c["band"] == "At Risk" else "NEW_WATCH"
            why = f" (new: {', '.join(new_signals)})" if new_signals else ""
            items.append((kind, sid, f"{c['account']} ({money(c['prior_arr'])}) moved {p['band']} → {c['band']}{why}"))
        elif BAND_RANK[c["band"]] < BAND_RANK[p["band"]]:
            items.append(("IMPROVED", sid, f"{c['account']} ({money(c['prior_arr'])}) improved {p['band']} → {c['band']}"))
        elif "PAST_DUE" in new_signals:
            items.append(("NOW_PAST_DUE", sid, f"{c['account']} ({money(c['prior_arr'])}) is now past its renewal date"))
    for sid, p in prev.items():
        if sid not in curr:
            items.append(("LEFT_WINDOW", sid, f"{p['account']} ({money(p['prior_arr'])}) is no longer open in the window "
                                              "(closed, renewed, or moved out)"))
    order = ["NEW_AT_RISK", "NOW_PAST_DUE", "NEW_IN_WINDOW", "NEW_WATCH", "IMPROVED", "LEFT_WINDOW"]
    items.sort(key=lambda i: order.index(i[0]))
    new_at_risk = sum(curr[s]["prior_arr"] for k, s, _ in items
                      if k == "NEW_AT_RISK" or (k == "NEW_IN_WINDOW" and curr[s]["band"] == "At Risk"))
    # account name and prior ARR behind each change, so a message about the changes can be fact-checked
    accounts = {(curr.get(s) or prev[s])["account"]: (curr.get(s) or prev[s])["prior_arr"] for _, s, _ in items}
    return {"baseline": False, "items": items, "new_at_risk_arr": new_at_risk, "accounts": accounts}


def headline(changes: dict) -> str:
    """One line for the notification."""
    if changes["baseline"]:
        return "First brief: baseline set"
    n = sum(1 for k, _, _ in changes["items"] if k in ("NEW_AT_RISK", "NEW_IN_WINDOW", "NOW_PAST_DUE"))
    if not changes["items"]:
        return "No changes since the last brief"
    if n == 0:
        return f"{len(changes['items'])} change(s), no new risk"
    return f"{n} renewal(s) newly at risk or past due, {money(changes['new_at_risk_arr'])} newly at risk"
