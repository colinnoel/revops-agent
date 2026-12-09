"""Delivery eval (v2): grade everything the agent would send, against the answer key.

    uv run --project revops_mcp python evals/run_delivery_eval.py            # 3 runs
    uv run --project revops_mcp python evals/run_delivery_eval.py --runs 1

Nothing is posted to Slack and no Gmail drafts are created: it runs the same pipeline as
brief/deliver.py in dry-run mode, then grades it in plain code.

  Routing (code, checked against the answer key, not the tools):
    each rep gets exactly their renewals that need action, each manager exactly their team's,
    the CS leader exactly the low-usage / escalation renewals, the CRO + RevOps the top 3 at risk,
    and every account that needs outreach gets one customer email.
  Every run (Claude writes, code grades):
    each Slack message: right deals (the CRO's must also cover the overnight change), no one else's
      deals, real $ / % / case numbers, links, draft links
    each customer email: no internal language, an active contact at the right account, only its own cases
Results are saved under evals/results/delivery-<timestamp>/ (gitignored).
"""
import argparse
import copy
import datetime as dt
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [os.path.join(ROOT, "revops_mcp"), os.path.join(ROOT, "brief"), os.path.join(ROOT, "evals")]

import deliver  # noqa: E402
from changes import diff, snapshot  # noqa: E402
from factcheck import known_facts  # noqa: E402
from messages import write_all  # noqa: E402
from routing import CS_SIGNALS, load_team, route  # noqa: E402
from run_answer_eval import answer_key, loaded_as_of  # noqa: E402
from salesforce import Salesforce  # noqa: E402


def expected_routing(key: list[dict], team: dict) -> dict:
    """Who should see which renewals, worked out from the answer key alone."""
    rows = [k for k in key if "yes" in (k["in_scope_this_quarter"], k["in_scope_next_quarter"])]

    def gap(k):
        rep_at_risk = k["rep_status"].startswith("At Risk")
        return (k["rep_status"] == "On Track" and k["band"] == "At Risk") or (rep_at_risk and k["band"] == "Healthy")
    action = [k for k in rows if k["band"] != "Healthy" or gap(k)]
    manager = {r["name"]: r["manager"] for r in team["reps"]}
    exp = {r["name"]: {k["renewal_id"] for k in action if k["rep"] == r["name"]} for r in team["reps"]}
    for m in team["managers"]:
        exp[m["name"]] = {k["renewal_id"] for k in action if manager[k["rep"]] == m["name"]}
    exp[team["cs_leader"]["name"]] = {k["renewal_id"] for k in rows if CS_SIGNALS & set(k["signals"].split(";"))}
    at_risk = sorted((k for k in rows if k["band"] == "At Risk"), key=lambda k: -float(k["prior_arr"]))
    exp[f"{team['cro']['name']} and {team['revops']['name']}"] = {k["renewal_id"] for k in at_risk[:3]}
    exp["_outreach_accounts"] = {k["account"] for k in rows if k["band"] != "Healthy"}
    return exp


def simulated_changes(results) -> dict:
    """Pretend the smallest At Risk renewal was only Watch at the last delivery, so every run has a
    'What changed' item to report (and the CRO message's handling of it gets graded)."""
    curr = snapshot(*results.values())
    sid = min((s for s, r in curr.items() if r["band"] == "At Risk"), key=lambda s: curr[s]["prior_arr"])
    prev = copy.deepcopy(curr)
    prev[sid].update(band="Watch", signals=prev[sid]["signals"][1:])
    return diff(prev, curr)


def check_routing(packets, plans, exp) -> list[tuple[str, bool, str]]:
    out = []
    for p in packets:
        got = {r["demo_id"] for r in p["items"]}
        want = exp[p["reader"]]
        detail = "" if got == want else f"missing {sorted(want - got)}, extra {sorted(got - want)}"
        out.append((f"routing: {p['reader']} ({p['role']}) gets exactly the right renewals", got == want, detail))
    got = {p["account"] for p in plans}
    want = exp["_outreach_accounts"]
    out.append(("routing: one customer email per account that needs outreach", got == want,
                "" if got == want else f"missing {sorted(want - got)}, extra {sorted(got - want)}"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3, help="Claude's writing varies, so run several times")
    ap.add_argument("--model")
    args = ap.parse_args()

    as_of, seed = loaded_as_of()
    key = answer_key(as_of, seed)
    sf = Salesforce(os.environ.get("REVOPS_ORG", "revops-demo"))
    team = load_team()
    out_dir = os.path.join(ROOT, "evals/results", "delivery-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    print(f"Demo data as of {as_of}. Results: {out_dir}\n")

    # Routing is plain code, so it's checked once, against the answer key
    results, all_open = deliver.score(sf, as_of)
    facts = known_facts(sf, all_open, results["this_quarter"])
    changes = simulated_changes(results)
    print("Overnight change used in every run: " + "; ".join(t for _, _, t in changes["items"]) + "\n")
    exp = expected_routing(key, team)
    plans = deliver.outreach.plan(sf, results, team)
    routing = check_routing(route(results, changes, team), plans, exp)
    for name, ok, detail in routing:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"\n      ✗ {detail}" if detail else ""))
    print()

    totals = {"messages": [0, 0], "emails": [0, 0]}
    cost = 0.0
    for i in range(1, args.runs + 1):
        results, _ = deliver.score(sf, as_of)  # fresh copy each run
        drafts, c = deliver.outreach.write(plans, facts["all_accounts"], True, args.model)
        cost += c
        for n, d in enumerate(drafts):  # stand-in links so the rep messages' draft links are tested too
            if not d["problems"]:
                d["draft"] = {"url": f"https://mail.google.com/mail/#drafts?compose=eval-{i}-{n}",
                              "to_name": d["to"]["name"]}
        deliver.attach_drafts(results, drafts)
        written = write_all(route(results, changes, team), facts["all_accounts"], facts["known_cases"], args.model)
        cost += sum(m["cost"] for m in written)

        run_dir = os.path.join(out_dir, f"run{i}")
        os.makedirs(run_dir, exist_ok=True)
        for m in written:
            with open(os.path.join(run_dir, f"{m['channel']}.md"), "w") as f:
                f.write(m["text"] + "\n\n---\n" + "\n".join(f"{'✓' if ok else '✗'} {n} {d}" for n, ok, d in m["checks"]))
        with open(os.path.join(run_dir, "customer-emails.json"), "w") as f:
            json.dump([{k: d.get(k) for k in ("account", "to", "subject", "body", "problems")} for d in drafts],
                      f, indent=1)

        m_ok, e_ok = sum(m["ok"] for m in written), sum(not d["problems"] for d in drafts)
        totals["messages"][0] += m_ok; totals["messages"][1] += len(written)
        totals["emails"][0] += e_ok; totals["emails"][1] += len(drafts)
        print(f"Run {i}: {m_ok}/{len(written)} Slack messages passed · {e_ok}/{len(drafts)} customer emails passed")
        for m in written:
            for n, ok, d in m["checks"]:
                if not ok:
                    print(f"      ✗ {m['reader']} ({m['role']}): {n}: {d}")
        for d in drafts:
            if d["problems"]:
                print(f"      ✗ email to {d['account']}: {'; '.join(d['problems'])}")

    r_ok = sum(ok for _, ok, _ in routing)
    print(f"\nRouting: {r_ok}/{len(routing)} checks passed")
    print(f"Slack messages: {totals['messages'][0]}/{totals['messages'][1]} passed every check")
    print(f"Customer emails: {totals['emails'][0]}/{totals['emails'][1]} passed every check")
    print(f"Claude usage: ${cost:.2f} at API prices")
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump({"as_of": as_of.isoformat(), "runs": args.runs, "routing": [r_ok, len(routing)], **totals,
                   "usage_usd": round(cost, 2)}, f, indent=1)
    perfect = r_ok == len(routing) and all(a == b for a, b in totals.values())
    sys.exit(0 if perfect else 1)


if __name__ == "__main__":
    main()
