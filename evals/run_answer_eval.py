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

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "revops_mcp"))

import risk  # noqa: E402
from factcheck import known_facts  # noqa: E402
from grader import grade  # noqa: E402
from headless import ask_claude  # noqa: E402
from salesforce import Salesforce  # noqa: E402

QUESTIONS = {
    "this_quarter": ("Which renewals are at risk this quarter and why?", "in_scope_this_quarter"),
    "next_quarter": ("Which renewals are at risk next quarter and why?", "in_scope_next_quarter"),
}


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
    """Risk levels come from the independent answer key; the 'is this real?' sets come from the org."""
    period_result = risk.assess_renewals(sf, period, as_of)
    tool = {r["demo_id"]: r for r in period_result["renewals"]}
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
            "on_track": k[scope_col.replace("in_scope", "on_track_pick")] == "yes",
        })
    return {
        "records": records,
        "at_risk_total": sum(r["prior_arr"] for r in records if r["band"] == "At Risk"),
        **known_facts(sf, risk.assess_renewals(sf, "all_open", as_of), period_result),
    }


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
