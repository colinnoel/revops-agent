"""The proactive renewal-risk brief: runs on a schedule, nobody has to ask.

    uv run --project revops_mcp python brief/run_brief.py             # today's brief
    uv run --project revops_mcp python brief/run_brief.py --no-notify

1. Score this quarter and next (code), and compare with the last brief (code: revops_mcp/changes.py).
2. Claude writes the brief using the two read-only tools (headless, no file access).
3. The brief is fact-checked against live Salesforce data (revops_mcp/grader.py) before delivery.
4. Saved to briefs/<date>.md (and briefs/latest.md), plus a Mac notification with the headline.
   A brief that fails the fact-check is saved as <date>.FAILED.md, the notification says so, and the
   baseline isn't advanced, so the next brief still reports today's changes.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "revops_mcp"))

import risk  # noqa: E402
from changes import diff, headline, money, snapshot  # noqa: E402
from factcheck import truth_from_tools  # noqa: E402
from grader import MONEY, grade  # noqa: E402
from headless import ask_claude  # noqa: E402
from salesforce import Salesforce  # noqa: E402

SECTIONS = {"this_quarter": "# This quarter", "next_quarter": "# Next quarter"}


def load_state(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return None


def prompt_for(today: dt.date, changes: dict, prev_date: str | None) -> str:
    if changes["baseline"]:
        change_text = "This is the first brief. Write one line: \"First brief: this sets the baseline for tracking changes.\""
    elif not changes["items"]:
        change_text = 'There are no changes. Write one line: "No changes since the last brief."'
    else:
        change_text = ("Rewrite each of these computed changes as one short bullet, most important first. Keep every "
                       "account and $ figure exactly as given; do not add, drop or recompute any:\n" +
                       "\n".join(f"- {text}" for _, _, text in changes["items"]))
    since = f"since {prev_date}" if prev_date else "since the last brief"
    return f"""Write this morning's renewal-risk brief for a sales leader. Today is {today:%B %-d, %Y}.
Nobody asked for it, so it must stand on its own: lead with what matters.

Use exactly this structure, with these exact heading lines:

# Renewal risk brief: {today:%B %-d, %Y}

## What changed {since}
{change_text}

# This quarter
(Call get_renewal_risk with period "this_quarter", then use the standard format for risk questions from CLAUDE.md.)

# Next quarter
(Call get_renewal_risk with period "next_quarter", then use the standard format again.)

Each quarter section has its own ## headline, table, Why/Do blocks, and Links. Use the tools' numbers exactly."""


def split_sections(text: str) -> dict:
    """{'changes': ..., 'this_quarter': ..., 'next_quarter': ...} by the exact heading lines."""
    lines = text.splitlines()
    idx = {k: next((i for i, l in enumerate(lines) if l.strip() == h), None) for k, h in SECTIONS.items()}
    if None in idx.values():
        return {}
    a, b = idx["this_quarter"], idx["next_quarter"]
    return {"changes": "\n".join(lines[:a]), "this_quarter": "\n".join(lines[a + 1:b]),
            "next_quarter": "\n".join(lines[b + 1:])}


def fact_check(brief: str, truths: dict, changes: dict) -> list[tuple[str, bool, str]]:
    parts = split_sections(brief)
    if not parts:
        return [("brief has '# This quarter' and '# Next quarter' sections", False, "headings missing")]
    results = []
    for period in SECTIONS:
        for c in grade(parts[period], truths[period]):
            results.append((f"{period.replace('_', ' ')}: {c.name}", c.passed, c.detail))
    # "What changed": every change is mentioned, and every $ in it is one the code computed
    missing = [text for _, sid, text in changes["items"] if text.split(" (")[0] not in parts["changes"]]
    results.append(("what changed: every computed change is mentioned", not missing,
                    f"missing: {missing}" if missing else ""))
    allowed = {float(m.replace("$", "").replace(",", "").rstrip("KM")) * (1e6 if m.endswith("M") else 1e3 if m.endswith("K") else 1)
               for _, _, t in changes["items"] for m in re.findall(r"\$[\d,.]+[KM]?", t)}
    allowed.add(changes["new_at_risk_arr"])
    bad = []
    for num, suffix in MONEY.findall(parts["changes"]):
        mult = {"k": 1e3, "m": 1e6}.get(suffix.lower(), 1) if suffix else 1
        dec = len(num.split(".")[1]) if "." in num else 0
        v, tol = float(num.replace(",", "")) * mult, 0.5 * mult / 10 ** dec + 1e-6
        if not any(abs(v - a) <= tol for a in allowed):
            bad.append(f"${num}{suffix}")
    results.append(("what changed: no made-up $ figures", not bad, f"not computed: {bad}" if bad else ""))
    return results


def notify(title: str, message: str):
    if sys.platform != "darwin":
        return
    script = f"display notification {json.dumps(message)} with title {json.dumps(title)} sound name \"default\""
    subprocess.run(["osascript", "-e", script], capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--model")
    ap.add_argument("--dir", default=os.path.join(ROOT, "briefs"), help="where briefs and the baseline are kept")
    ap.add_argument("--baseline-only", action="store_true",
                    help="just record today's scores as the baseline (no brief, no Claude call)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.as_of) if args.as_of else dt.date.today()
    BRIEFS = os.path.abspath(args.dir)
    STATE = os.path.join(BRIEFS, "state.json")
    os.makedirs(BRIEFS, exist_ok=True)

    # 1. Score and compare with the last brief (all code)
    sf = Salesforce(os.environ.get("REVOPS_ORG", "revops-demo"))
    demo_only = os.environ.get("REVOPS_DEMO_ONLY", "true").lower() != "false"
    results = {p: risk.assess_renewals(sf, p, today, demo_only=demo_only) for p in SECTIONS}
    all_open = risk.assess_renewals(sf, "all_open", today, demo_only=demo_only)
    curr = snapshot(*results.values())
    if args.baseline_only:
        with open(STATE, "w") as f:
            json.dump({"date": today.isoformat(), "snapshot": curr}, f, indent=2)
        print(f"Baseline recorded: {len(curr)} renewals as of {today}.")
        return
    state = load_state(STATE)
    changes = diff(state["snapshot"] if state else None, curr)

    # 2. Claude writes the brief
    question = prompt_for(today, changes, state["date"] if state else None)
    if args.as_of:
        question += f"\nEvaluate everything as of {today.isoformat()} (pass as_of to the tools)."
    run = ask_claude(question, args.model)
    brief = run["answer"].strip() + "\n"

    # 3. Fact-check before delivery
    truths = {p: truth_from_tools(sf, all_open, results[p]) for p in SECTIONS}
    checks = fact_check(brief, truths, changes)
    ok = all(passed for _, passed, _ in checks)

    # 4. Deliver
    name = f"{today.isoformat()}{'' if ok else '.FAILED'}.md"
    path = os.path.join(BRIEFS, name)
    with open(path, "w") as f:
        f.write(brief)
        if not ok:
            f.write("\n---\n**Fact-check failed. Do not forward.**\n" +
                    "\n".join(f"- ✗ {n}: {d}" for n, p, d in checks if not p) + "\n")
    if ok:
        shutil.copyfile(path, os.path.join(BRIEFS, "latest.md"))
        with open(STATE, "w") as f:
            json.dump({"date": today.isoformat(), "snapshot": curr}, f, indent=2)
    at_risk = sum(results[p]["summary"]["at_risk"]["prior_arr"] for p in SECTIONS)
    summary = f"{money(at_risk)} at risk this quarter and next. {headline(changes)}."
    if not args.no_notify:
        notify("Renewal risk brief" if ok else "Renewal brief FAILED fact-check",
               summary if ok else f"Review before using: {path}")

    print(f"{'PASSED' if ok else 'FAILED'} fact-check ({sum(p for _, p, _ in checks)}/{len(checks)} checks). "
          f"{run['seconds']}s, ${run['cost']:.2f}, tools: {', '.join(run['tools'])}")
    for n, p, d in checks:
        if not p:
            print(f"  ✗ {n}: {d}")
    print(f"{summary}\nBrief: {path}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
