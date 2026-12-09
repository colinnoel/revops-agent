"""Who sees what. Plain code, so routing is predictable and testable.

  Rep          their own renewals that need action (At Risk, Watch, or a rep-vs-data gap ⚠️)
  Manager      the same, for every rep on their team, grouped by rep
  CRO + RevOps totals per quarter, hidden-risk $, what changed, the top 3 at-risk renewals,
               and the On Track examples (code picks them in risk.on_track_picks)
  CS leader    only what CS can fix: renewals with low or falling usage, or open escalations

Reps and managers come from config/team.json in the demo, or from the record owner and the
owner's manager in a real org.
"""
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CS_SIGNALS = {"LOW_USAGE", "USAGE_FALLING", "ESCALATIONS"}
QUARTERS = {"this_quarter": "This quarter", "next_quarter": "Next quarter"}


def load_team(path=None) -> dict:
    with open(path or os.path.join(ROOT, "config", "team.json")) as f:
        return json.load(f)


def needs_action(r: dict) -> bool:
    return r["band"] != "Healthy" or bool(r["rep_vs_evidence"])


def _rows(results: dict) -> list[dict]:
    """All scored renewals from both quarters, each tagged with its quarter."""
    return [dict(r, quarter=QUARTERS[q]) for q in QUARTERS for r in results[q]["renewals"]]


def _by_risk(rows):
    rank = {"At Risk": 0, "Watch": 1, "Healthy": 2}
    return sorted(rows, key=lambda r: (rank[r["band"]], -(r["prior_arr"] or 0)))


def manager_of(rep: str, row: dict, team: dict) -> str | None:
    for r in team["reps"]:
        if r["name"] == rep:
            return r["manager"]
    return row.get("owner_manager")  # real org: the owner's manager in Salesforce


def route(results: dict, changes: dict, team: dict) -> list[dict]:
    """One packet per reader: {reader, role, channel, items, ...}. results = {quarter: assess_renewals(...)}."""
    rows = _rows(results)
    packets = []

    for rep in team["reps"]:
        mine = _by_risk([r for r in rows if r["rep"] == rep["name"] and needs_action(r)])
        packets.append({"reader": rep["name"], "role": "rep", "channel": rep["preview_channel"], "items": mine})

    for mgr in team["managers"]:
        team_rows = [r for r in rows if manager_of(r["rep"], r, team) == mgr["name"] and needs_action(r)]
        reps = sorted({r["rep"] for r in team_rows})
        packets.append({"reader": mgr["name"], "role": "manager", "channel": mgr["preview_channel"],
                        "items": _by_risk(team_rows),
                        "by_rep": {rep: _by_risk([r for r in team_rows if r["rep"] == rep]) for rep in reps}})

    at_risk = _by_risk([r for r in rows if r["band"] == "At Risk"])
    packets.append({
        "reader": f"{team['cro']['name']} and {team['revops']['name']}", "role": "cro_revops",
        "channel": team["cro"]["preview_channel"],
        "totals": {QUARTERS[q]: {k: results[q]["summary"][k] for k in
                                 ("renewals", "at_risk", "watch", "hidden_risk", "unsupported_flags")}
                   for q in QUARTERS},
        "changes": [text for _, _, text in changes.get("items", [])],
        "changed_accounts": changes.get("accounts", {}),
        # record links for changed accounts (soonest renewal), so Claude never has to invent one
        "changed_account_urls": {a: next((r.get("url") for r in sorted(rows, key=lambda r: r.get("renewal_date") or "")
                                          if r["account"] == a), None) for a in changes.get("accounts", {})},
        "new_at_risk_arr": changes.get("new_at_risk_arr", 0),
        "baseline": changes.get("baseline", False),
        "items": sorted(at_risk, key=lambda r: -(r["prior_arr"] or 0))[:3],
        "on_track": [dict(r, quarter=QUARTERS[q]) for q in QUARTERS for r in results[q].get("on_track", [])],
    })

    cs = []
    for r in rows:
        sig = [s for s in r["signals"] if s["code"] in CS_SIGNALS]
        if sig:
            cs.append(dict(r, signals=sig))
    packets.append({"reader": team["cs_leader"]["name"], "role": "cs_leader",
                    "channel": team["cs_leader"]["preview_channel"], "items": _by_risk(cs)})
    return packets
