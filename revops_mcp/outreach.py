"""Customer outreach drafts (Gmail). Drafts only: nothing is ever sent by the agent.

1. Plan (code): one email per account with an At Risk or Watch renewal. Pick the recipient (an active
   contact at that account: the champion if still there, otherwise the most senior person) and the
   talking points from the warning signs.
2. Write (Claude, no tools): a short, human email from the rep.
3. Check (code): no internal language, no $ or %, right recipient, only that account's own case numbers.
4. Save (Claude, allowed ONLY Gmail create_draft; send/reply/forward are blocked). Code then confirms
   each draft was created with exactly the checked recipient, subject, and body.
"""
import json
import re

from headless import ask_claude
from salesforce import soql_ids

# Talking points per warning sign, in priority order (the first two that apply are used).
THEMES = [
    ("ESCALATIONS", "Acknowledge their open support issue {cases} by name, say you're personally following it, "
                    "and offer a short call to walk through the fix plan and timeline."),
    ("CHAMPION_LEFT", "{former} has moved on. Introduce yourself as their point of contact, and ask for 20 minutes "
                      "to understand their priorities for the coming year."),
    ("BUYER_LEFT", "Since {buyer} has moved on, ask who now looks after decisions about the product, and offer a "
                   "short introduction call with them."),
    ("LOW_USAGE", "Offer a free adoption session to help more of their team get value from the product."),
    ("USAGE_FALLING", "Offer a short refresher session for their team, and ask whether anything has changed in how "
                      "they work."),
    ("DOWNSELL", "Offer a value review before the renewal: what's working, what isn't, and what they need."),
    ("PAST_DUE", "Their renewal date has passed. Politely confirm the renewal timeline and next steps."),
    ("SLIPPING", "Confirm the renewal timeline and the next steps to get it done before the renewal date."),
    ("STALLED", "Suggest a short call to plan the renewal together."),
    ("GONE_QUIET", "Check in: it's been a while, and you'd like to hear how things are going."),
    ("ONE_CONTACT", "Ask whether anyone else on their team should join the next check-in, so you can support "
                        "everyone who relies on the product."),
]
SENIORITY = [r"\b(chief|ceo|cfo|cro|cto|coo|cio|president)\b", r"\b(svp|evp|vp|vice president)\b",
             r"\bhead of\b", r"\bdirector\b", r"\bmanager\b"]
# Words that must never reach a customer.
INTERNAL = r"\b(risk|risky|score[sd]?|churn\w*|downsell\w*|on track|at risk|renewal status|pipeline|forecast|" \
           r"quota|crm|salesforce|signal|flag(ged)?|champion|hidden|evidence|rubric|utiliz\w*|prior arr|arr)\b"


def _seniority(title: str) -> int:
    t = (title or "").lower()
    return next((i for i, pat in enumerate(SENIORITY) if re.search(pat, t)), len(SENIORITY))


def pick_recipient(contacts: list[dict]) -> dict | None:
    """An active contact: the champion if still at the company, otherwise the most senior person.
    is_champion comes from the Champion contact role on the account's deals."""
    active = [c for c in contacts if not c.get("Left_Company__c") and c.get("Email")]
    champs = [c for c in active if c.get("is_champion")]
    if champs:
        return champs[0]
    return min(active, key=lambda c: (_seniority(c.get("Title")), c["Name"]), default=None)


def plan(sf, results: dict, team: dict) -> list[dict]:
    """One outreach plan per account that has an At Risk or Watch renewal (soonest renewal first)."""
    rows = sorted((r for q in results.values() for r in q["renewals"] if r["band"] != "Healthy"),
                  key=lambda r: r["renewal_date"])
    by_acct = {}
    for r in rows:
        by_acct.setdefault(r["account_id"], []).append(r)
    if not by_acct:
        return []
    ids = soql_ids(list(by_acct))
    contacts, cases = {}, {}
    champion_ids = {r["ContactId"] for r in sf.query(
        f"SELECT ContactId FROM OpportunityContactRole WHERE Role = 'Champion' AND Opportunity.AccountId IN {ids}")}
    buyer_ids = {r["ContactId"] for r in sf.query(
        f"SELECT ContactId FROM OpportunityContactRole WHERE Role = 'Economic Buyer' AND Opportunity.AccountId IN {ids}")}
    for c in sf.query(f"SELECT Id, AccountId, Name, FirstName, Title, Email, Left_Company__c "
                      f"FROM Contact WHERE AccountId IN {ids}"):
        c["is_champion"] = c["Id"] in champion_ids
        contacts.setdefault(c["AccountId"], []).append(c)
    for c in sf.query(f"SELECT AccountId, CaseNumber, Subject FROM Case WHERE IsClosed = false "
                      f"AND Priority = 'High' AND AccountId IN {ids}"):
        cases.setdefault(c["AccountId"], []).append(c)

    plans = []
    for acc, rs in by_acct.items():
        to = pick_recipient(contacts.get(acc, []))
        if not to:
            continue
        codes = {s["code"] for r in rs for s in r["signals"]}
        former = [c for c in contacts.get(acc, []) if c["is_champion"] and c.get("Left_Company__c")]
        fill = {"cases": ", ".join(f"(case #{c['CaseNumber']}: {c['Subject']})" for c in cases.get(acc, [])),
                "former": former[0]["Name"] if former else "Their previous main contact"}
        buyers = [c for c in contacts.get(acc, []) if c["Id"] in buyer_ids and c.get("Left_Company__c")]
        fill["buyer"] = buyers[0]["Name"] if buyers else "their previous decision-maker"
        points = [text.format(**fill) for code, text in THEMES if code in codes][:2]
        plans.append({
            "account_id": acc, "account": rs[0]["account"], "rep": rs[0]["rep"], "renewal_date": rs[0]["renewal_date"],
            "to": {"name": to["Name"], "first_name": to.get("FirstName") or to["Name"].split()[0],
                   "title": to.get("Title"), "email": to["Email"]},
            "points": points or ["Check in ahead of the renewal and offer a short call."],
            "allowed_cases": sorted(c["CaseNumber"] for c in cases.get(acc, [])),
            "case_subjects": [c["Subject"] for c in cases.get(acc, [])],
            "active_emails": sorted(c["Email"] for c in contacts.get(acc, []) if not c.get("Left_Company__c")),
        })
    return plans


WRITE_PROMPT = """You are writing customer emails for account reps at a B2B software company. For each item, write a
short, warm, plain-text email FROM the rep TO the named customer contact, covering the talking points.
Rules: 60-120 words. Sound like a person, not a template. Greet by first name, sign off with the rep's full name.
Never mention internal things: no dollar amounts, no percentages, no scores, no "risk", "churn", "downsell",
"champion", "usage data", "CRM", or how the rep's company tracks the account. Mention a case number only if the
talking points give it. No placeholders like [link] or [date]; suggest "next week" instead of a specific date.
Reply with ONLY a JSON array: [{"account": ..., "subject": ..., "body": ...}] in the same order.

Items:
"""


def leak_check(d: dict, p: dict, all_accounts: list[str], demo_only: bool) -> list[str]:
    """Problems that would block this draft. Empty list = safe to save."""
    text = f"{d.get('subject', '')}\n{d.get('body', '')}"
    probs = []
    if not d.get("subject") or not d.get("body"):
        probs.append("missing subject or body")
    # the customer's own case titles are their words, not ours (e.g. "Integration errors after CRM upgrade")
    terms = lambda t: {m.group(0).lower() for m in re.finditer(INTERNAL, t, re.I)}
    hits = sorted(terms(text) - terms(" ".join(p.get("case_subjects", []))))
    if hits:
        probs.append(f"internal language: {hits}")
    if re.search(r"\$\s?\d|\d\s?%|\bpercent\b", text, re.I):
        probs.append("contains $ or %")
    bad_cases = [c for c in re.findall(r"\b\d{8}\b", text) if c not in p["allowed_cases"]]
    if bad_cases:
        probs.append(f"case numbers not from this account: {bad_cases}")
    others = [a for a in all_accounts if a != p["account"] and re.search(rf"\b{re.escape(a)}\b", text)]
    if others:
        probs.append(f"mentions other accounts: {others}")
    if re.search(r"\[[^\]]*\]|\{[^}]*\}", text):
        probs.append("unfilled placeholder")
    if p["to"]["email"] not in p["active_emails"]:
        probs.append("recipient is not an active contact at this account")
    if demo_only and not p["to"]["email"].endswith(".example.com"):
        probs.append("demo mode: recipient must be an example.com address")
    return probs


def write(plans: list[dict], all_accounts: list[str], demo_only: bool, model=None) -> tuple[list[dict], float]:
    """Claude writes every email in one call; each is leak-checked. Returns (drafts, cost)."""
    if not plans:
        return [], 0.0
    items = [{"account": p["account"], "rep": p["rep"], "to": p["to"], "talking_points": p["points"]} for p in plans]
    run = ask_claude(WRITE_PROMPT + json.dumps(items, indent=1), model, use_tools=False)
    raw = run["answer"]
    try:
        emails = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
    except ValueError:
        emails = []
    by_acct = {e.get("account"): e for e in emails if isinstance(e, dict)}
    out = []
    for p in plans:
        d = by_acct.get(p["account"], {})
        d = {"subject": (d.get("subject") or "").strip(), "body": (d.get("body") or "").strip()}
        out.append({**p, **d, "problems": leak_check(d, p, all_accounts, demo_only)})
    return out, run["cost"]


GMAIL_CREATE = "mcp__claude_ai_Gmail__create_draft"
GMAIL_BLOCKED = [f"mcp__claude_ai_Gmail__{t}" for t in
                 ("send_message", "reply", "forward", "update_draft", "delete_draft", "trash_message", "trash_thread")]


def clean_url(url: str) -> str:
    """Drop Gmail's authuser=<email> so the user's address never lands in Slack."""
    return re.sub(r"\?authuser=[^&#]*&?", "?", url).replace("?#", "#")


def save(drafts: list[dict], model=None) -> tuple[list[dict], float]:
    """Create Gmail drafts for the drafts that passed the leak check, then confirm each one in code."""
    ok = [d for d in drafts if not d["problems"]]
    if not ok:
        return drafts, 0.0
    spec = [{"to": [d["to"]["email"]], "subject": d["subject"], "body": d["body"]} for d in ok]
    prompt = ("Create one Gmail draft for each item below by calling create_draft once per item, using the to, subject "
              "and body EXACTLY as given (no changes, no signature). Do not send anything. Then reply DONE.\n\n"
              + json.dumps(spec, indent=1))
    run = ask_claude(prompt, model, allowed=[GMAIL_CREATE], disallowed=GMAIL_BLOCKED)
    if any(c["name"] != GMAIL_CREATE for c in run["calls"]):
        raise RuntimeError(f"Unexpected tool call during draft creation: {[c['name'] for c in run['calls']]}")
    results = [r for r in run["results"]]
    for d in ok:
        idx = next((i for i, c in enumerate(run["calls"]) if c["input"].get("to") == [d["to"]["email"]]), None)
        call = run["calls"][idx] if idx is not None else None
        res = results[idx] if idx is not None and idx < len(results) else {"text": "", "is_error": True}
        url = re.search(r'"?viewUrl"?\s*[:=]\s*"?([^"\s,}]+)', res["text"] or "")
        did = re.search(r'"?id"?\s*[:=]\s*"?([A-Za-z0-9_-]{6,})', res["text"] or "")
        if not call:
            d["problems"].append("draft was not created")
        elif (call["input"].get("subject"), call["input"].get("body")) != (d["subject"], d["body"]):
            d["problems"].append("draft text differs from the checked text")
        elif res["is_error"] or not url:
            d["problems"].append(f"Gmail error: {(res['text'] or '')[:200]}")
        else:
            d["draft"] = {"url": clean_url(url.group(1)), "id": did.group(1) if did else None, "to_name": d["to"]["name"]}
    return drafts, run["cost"]
