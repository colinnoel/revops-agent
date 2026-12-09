"""v2: deliver the brief to the right people.

    uv run --project revops_mcp python brief/deliver.py             # write, fact-check, post to Slack
    uv run --project revops_mcp python brief/deliver.py --dry-run   # everything except posting

1. Score this quarter and next, and work out what changed since the last delivery (code).
2. Route: which deals each reader sees (code, revops_mcp/routing.py).
3. Customer outreach: Claude writes an email per account that needs one; code leak-checks it; a run
   that can ONLY create Gmail drafts saves it (never sent). Reps get a link to their drafts.
4. Claude writes each reader's Slack message from those facts; code fact-checks every message.
5. Post each message that passes to that reader's channel (preview mode: the demo stand-in channels),
   and log every action to #revops-agent-log. A message that fails its fact-check is not posted.
"""
import argparse
import datetime as dt
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "revops_mcp"))

import outreach  # noqa: E402
import risk  # noqa: E402
from changes import diff, headline, snapshot  # noqa: E402
from factcheck import known_facts  # noqa: E402
from messages import write_all  # noqa: E402
from routing import QUARTERS, load_team, route  # noqa: E402
from salesforce import Salesforce  # noqa: E402

ROLE_LABEL = {"rep": "rep", "manager": "sales manager", "cro_revops": "CRO + RevOps", "cs_leader": "CS leader"}
LEDGER = os.path.join(ROOT, "briefs", "gmail-drafts.json")  # every Gmail draft created, so none is ever duplicated


def score(sf, today, demo_only=True):
    """This quarter and next, plus all open renewals (for the fact-check)."""
    results = {q: risk.assess_renewals(sf, q, today, demo_only=demo_only) for q in QUARTERS}
    return results, risk.assess_renewals(sf, "all_open", today, demo_only=demo_only)


def draft_key(d, today):
    """Same day, same account, same recipient, same talking points: the same email."""
    return f"{today.isoformat()}|{d['account']}|{d['to']['email']}|{'|'.join(d['points'])}"  # names survive reloads


def make_drafts(sf, results, team, facts, demo_only, today, model=None, save=True):
    """Customer emails: plan (code), write (Claude), leak-check (code), and if save: create Gmail drafts.
    A draft created earlier today for the same email is reused instead of creating a duplicate."""
    plans = outreach.plan(sf, results, team)
    ledger = json.load(open(LEDGER)) if os.path.exists(LEDGER) else {}  # dry runs reuse, but never create
    reused = [{**ledger[draft_key(p, today)], "account_id": p["account_id"], "rep": p["rep"]}
              for p in plans if draft_key(p, today) in ledger]
    todo = [p for p in plans if draft_key(p, today) not in ledger]
    drafts, cost = outreach.write(todo, facts["all_accounts"], demo_only, model) if todo else ([], 0.0)
    if save and drafts:
        drafts, c = outreach.save(drafts, model)
        cost += c
        for d in drafts:
            if d.get("draft"):
                ledger[draft_key(d, today)] = d
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        json.dump(ledger, open(LEDGER, "w"), indent=1, default=str)
    order = {p["account_id"]: i for i, p in enumerate(plans)}
    return sorted(reused + drafts, key=lambda d: order[d["account_id"]]), len(reused), cost


def attach_drafts(results, drafts):
    """Link each draft from the account's soonest renewal, so the rep's message points to it once."""
    linked = set()
    for q in QUARTERS:
        for r in sorted(results[q]["renewals"], key=lambda r: r["renewal_date"]):
            d = next((d for d in drafts if d["account_id"] == r["account_id"] and d.get("draft")), None)
            if d and r["account_id"] not in linked:
                r["outreach_draft"] = d["draft"]
                linked.add(r["account_id"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(ROOT, "briefs"))
    ap.add_argument("--as-of", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--dry-run", action="store_true", help="write and fact-check, but don't post to Slack")
    ap.add_argument("--model")
    ap.add_argument("--no-drafts", action="store_true", help="skip customer email drafts")
    ap.add_argument("--baseline-only", action="store_true", help="just record today's scores as the baseline")
    ap.add_argument("--note", default="", help="a line added to the log summary (e.g. for demos)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.as_of) if args.as_of else dt.date.today()
    out_dir = os.path.join(os.path.abspath(args.dir), "deliveries", today.isoformat())
    os.makedirs(out_dir, exist_ok=True)
    state_path = os.path.join(os.path.abspath(args.dir), "delivery_state.json")

    # 1. Score and compare
    sf = Salesforce(os.environ.get("REVOPS_ORG", "revops-demo"))
    demo_only = os.environ.get("REVOPS_DEMO_ONLY", "true").lower() != "false"
    results, all_open = score(sf, today, demo_only)
    curr = snapshot(*results.values())
    if args.baseline_only:
        json.dump({"date": today.isoformat(), "snapshot": curr}, open(state_path, "w"), indent=2)
        print(f"Baseline recorded: {sum(len(r['renewals']) for r in results.values())} renewals as of {today}.")
        return
    prev = json.load(open(state_path)) if os.path.exists(state_path) else None
    changes = diff(prev["snapshot"] if prev else None, curr)

    team = load_team()
    facts = known_facts(sf, all_open, results["this_quarter"])

    # 3. Customer outreach drafts (linked from the rep's message)
    drafts, draft_cost = [], 0.0
    if not args.no_drafts:
        drafts, n_reused, draft_cost = make_drafts(sf, results, team, facts, demo_only, today, args.model,
                                                   save=not args.dry_run)
        if n_reused:
            print(f"Reusing {n_reused} Gmail draft(s) already created today for the same email")
        attach_drafts(results, drafts)
        with open(os.path.join(out_dir, "customer-drafts.md"), "w") as f:
            for d in drafts:
                f.write(f"## {d['account']} → {d['to']['name']} <{d['to']['email']}> (from {d['rep']})\n"
                        f"Problems: {d['problems'] or 'none'}\nSubject: {d['subject']}\n\n{d['body']}\n\n")

    # 2. Route  4. Write + fact-check
    packets = route(results, changes, team)
    written = write_all(packets, facts["all_accounts"], facts["known_cases"], args.model)

    # 4. Post and log
    slack = None if args.dry_run else __import__("slack").Slack()
    if slack:
        for ch in {m["channel"] for m in packets} | {team["log_channel"]}:
            slack.ensure_channel(ch)
    log_lines = []
    for m in written:
        who = f"{m['reader']} ({ROLE_LABEL[m['role']]})"
        with open(os.path.join(out_dir, f"{m['channel']}.md"), "w") as f:
            f.write(m["text"] + "\n\n---\n" + "\n".join(f"{'✓' if ok else '✗'} {n} {d}" for n, ok, d in m["checks"]))
        if not m["ok"]:
            fails = "; ".join(f"{n}: {d}" for n, ok, d in m["checks"] if not ok)
            log_lines.append(f"❌ {who}: *not sent*, failed fact-check ({fails})")
            continue
        if slack:
            link = slack.post(m["channel"], f"_Preview: would go to {who} as a DM_\n\n{m['text']}")
            log_lines.append(f"✅ {who}: <{link}|message posted> ({len(m['items'])} renewal(s))")
        else:
            log_lines.append(f"✅ {who}: passed fact-check ({len(m['items'])} renewal(s)) [dry run, not posted]")

    for d in drafts:
        who = f"{d['to']['name']} at {d['account']} (from {d['rep']})"
        if d["problems"]:
            log_lines.append(f"❌ Customer email to {who}: *not drafted* ({'; '.join(d['problems'])})")
        elif d.get("draft"):
            log_lines.append(f"📧 Customer email to {who}: <{d['draft']['url']}|Gmail draft created> (not sent)")
        else:
            log_lines.append(f"📧 Customer email to {who}: passed leak check [dry run, not drafted]")

    ok = all(m["ok"] for m in written) and not any(d["problems"] for d in drafts)
    cost = sum(m["cost"] for m in written) + draft_cost
    summary = (f"*Renewal brief delivery, {today:%b %-d, %Y}*{' · ' + args.note if args.note else ''} · {headline(changes)} · "
               f"{sum(m['ok'] for m in written)}/{len(written)} messages passed fact-check · "
               f"{sum(not d['problems'] for d in drafts)}/{len(drafts)} customer emails passed leak check · ${cost:.2f}")
    if slack:
        slack.post(team["log_channel"], summary + "\n" + "\n".join(log_lines))
    if ok and not args.dry_run:
        json.dump({"date": today.isoformat(), "snapshot": curr}, open(state_path, "w"), indent=2)

    print(summary.replace("*", ""))
    for line in log_lines:
        print(" ", re.sub(r"<[^|>]+\|([^>]+)>", r"\1", line).replace("*", ""))
    print(f"Messages saved in {out_dir}")
    sys.exit(0 if ok else 1)


import re  # noqa: E402  (used for printing Slack links as plain text)

if __name__ == "__main__":
    main()
