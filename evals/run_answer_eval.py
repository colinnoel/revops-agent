"""Answer eval: ask Claude the business question, then grade its written answer against the answer key.

    uv run --project revops_mcp python evals/run_answer_eval.py            # 3 runs per quarter
    uv run --project revops_mcp python evals/run_answer_eval.py --runs 1 --period this_quarter

Claude runs headless with NO built-in tools (it can't read files or run commands) and only the two
read-only revops tools, exactly as a user's question would. Grading is plain code (revops_mcp/grader.py).
Answers and grades are saved under evals/results/<timestamp>/ (gitignored).
"""
import argparse
import csv
import datetime as dt
import json
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "revops_mcp"))

import risk  # noqa: E402
from grader import grade  # noqa: E402
from salesforce import Salesforce  # noqa: E402

QUESTIONS = {
    "this_quarter": ("Which renewals are at risk this quarter and why?", "in_scope_this_quarter"),
    "next_quarter": ("Which renewals are at risk next quarter and why?", "in_scope_next_quarter"),
}
TOOLS = ["mcp__revops__get_renewal_risk", "mcp__revops__get_renewal_detail"]


def loaded_as_of():
    path = os.path.join(ROOT, "scripts/demo-data/out/loaded_as_of.txt")
    if not os.path.exists(path):
        sys.exit("Demo data load date unknown: run scripts/demo-data/generate.py first.")
    date, seed = open(path).read().split()[:2]
    return dt.date.fromisoformat(date), seed


def answer_key(as_of, seed):
    subprocess.run(["python3", os.path.join(ROOT, "scripts/demo-data/generate.py"), "--no-load",
                    "--as-of", as_of.isoformat(), "--seed", seed], check=True, capture_output=True)
    with open(os.path.join(ROOT, "scripts/demo-data/out/answer_key.csv")) as f:
        return list(csv.DictReader(f))


def build_truth(sf, key, period, scope_col, as_of):
    """Risk levels come from the answer key; Salesforce Ids, case numbers and % come from the org."""
    tool = {r["demo_id"]: r for r in risk.assess_renewals(sf, period, as_of)["renewals"]}
    in_scope = [k for k in key if k[scope_col] == "yes"]
    if {k["renewal_id"] for k in in_scope} != set(tool) or any(tool[k["renewal_id"]]["band"] != k["band"]
                                                               for k in in_scope):
        sys.exit("The tools disagree with the answer key. Run the tests first: "
                 "uv run --project revops_mcp pytest revops_mcp/tests")
    records = []
    for k in in_scope:
        rep_at_risk = k["rep_status"].startswith("At Risk")
        records.append({
            "account": k["account"], "band": k["band"], "prior_arr": float(k["prior_arr"]),
            "amount": float(k["amount"]), "salesforce_id": tool[k["renewal_id"]]["salesforce_id"],
            "disagreement": (not rep_at_risk and k["band"] == "At Risk") or (rep_at_risk and k["band"] == "Healthy"),
        })
    money = {0.0}
    for k in key:
        p, a = float(k["prior_arr"]), float(k["amount"])
        money |= {p, a, abs(p - a)}
    for band in ("At Risk", "Watch", "Healthy"):
        money.add(sum(r["prior_arr"] for r in records if r["band"] == band))
        money.add(sum(r["amount"] for r in records if r["band"] == band))
    money |= {sum(r["prior_arr"] for r in records), sum(r["amount"] for r in records)}
    # rep-vs-evidence dollar totals the tool reports (hidden risk / unsupported flags)
    for hidden in (True, False):
        money.add(sum(r["prior_arr"] for r in records if r["disagreement"] and (r["band"] == "At Risk") == hidden))
    pcts = {a["License_Utilization__c"] for a in sf.query(
        "SELECT License_Utilization__c FROM Account WHERE Data_Source__c = 'Demo Data' "
        "AND License_Utilization__c != null")}
    for k in key:
        p, a = float(k["prior_arr"]), float(k["amount"])
        pcts.add(abs(a - p) / p * 100)
    ids = {o["Id"] for o in sf.query("SELECT Id FROM Opportunity WHERE Data_Source__c = 'Demo Data'")}
    return {
        "records": records,
        "at_risk_total": sum(r["prior_arr"] for r in records if r["band"] == "At Risk"),
        "all_accounts": sorted({k["account"] for k in key}),
        "known_money": money, "known_percents": pcts,
        "known_cases": {c["CaseNumber"] for c in sf.query("SELECT CaseNumber FROM Case WHERE Data_Source__c = 'Demo Data'")},
        "known_opp_ids": ids | {i[:15] for i in ids},
    }


def ask_claude(question, model=None):
    cmd = ["claude", "-p", question, "--output-format", "stream-json", "--verbose",
           "--tools", "", "--mcp-config", os.path.join(ROOT, ".mcp.json"), "--strict-mcp-config",
           "--no-session-persistence", "--allowedTools", *TOOLS]
    if model:
        cmd[3:3] = ["--model", model]
    start = time.time()
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    tools_used, final = [], {}
    for line in res.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            tools_used += [c["name"].split("__")[-1] for c in ev["message"].get("content", [])
                           if c.get("type") == "tool_use"]
        elif ev.get("type") == "result":
            final = ev
    if not final or final.get("is_error"):
        raise RuntimeError(f"Claude run failed: {final.get('result') if final else res.stderr[-1000:]}")
    return {"answer": final.get("result", ""), "tools": tools_used, "cost": final.get("total_cost_usd") or 0,
            "seconds": round(time.time() - start)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3, help="runs per question (answers vary, so run several)")
    ap.add_argument("--period", choices=["this_quarter", "next_quarter", "both"], default="both")
    ap.add_argument("--model", help="Claude model to test (default: Claude Code's default)")
    args = ap.parse_args()

    as_of, seed = loaded_as_of()
    key = answer_key(as_of, seed)
    sf = Salesforce(os.environ.get("REVOPS_ORG", "revops-demo"))
    out_dir = os.path.join(ROOT, "evals/results", dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    periods = list(QUESTIONS) if args.period == "both" else [args.period]
    suffix = "" if as_of == dt.date.today() else f" (as of {as_of.isoformat()})"
    print(f"Demo data as of {as_of}. Results: {out_dir}\n")

    summary, total_cost = [], 0.0
    for period in periods:
        question, scope_col = QUESTIONS[period]
        truth = build_truth(sf, key, period, scope_col, as_of)
        for i in range(1, args.runs + 1):
            run = ask_claude(question + suffix, args.model)
            checks = grade(run["answer"], truth)
            ok = all(c.passed for c in checks)
            total_cost += run["cost"]
            name = f"{period}-run{i}"
            with open(os.path.join(out_dir, f"{name}.md"), "w") as f:
                f.write(f"<!-- question: {question + suffix} | tools: {run['tools']} -->\n\n{run['answer']}\n")
            with open(os.path.join(out_dir, f"{name}.grade.json"), "w") as f:
                json.dump([c.__dict__ for c in checks], f, indent=2)
            summary.append((name, ok))
            print(f"{'PASS' if ok else 'FAIL'}  {name}  ({run['seconds']}s, ${run['cost']:.2f}, tools: {', '.join(run['tools'])})")
            for c in checks:
                if not c.passed:
                    print(f"      ✗ {c.name}: {c.detail}")
    passed = sum(ok for _, ok in summary)
    print(f"\n{passed}/{len(summary)} answers passed every check. Total cost ${total_cost:.2f}.")
    sys.exit(0 if passed == len(summary) else 1)


if __name__ == "__main__":
    main()
