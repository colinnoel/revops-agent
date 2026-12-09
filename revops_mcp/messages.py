"""Per-reader Slack messages: Claude writes each one from the routed facts, then code fact-checks it.

Claude gets the facts in the prompt (routing already decided who sees what) and has no tools.
Slack formatting: *bold*, _italic_, <url|text> links, no tables.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from grader import CASE_NO, MONEY, PERCENT, RUBRIC_PERCENTS
from headless import ask_claude

STYLE = """Write a Slack message (Slack mrkdwn: *bold*, _italic_, bullet lines starting with "• ", links as <url|Account name>).
No tables, no headings with #, no emoji other than 🔴 🟡 🟢 ⚠️ 📧. Keep it short: readable in about 10 seconds.
Write dates like "Dec 15" (add the year only if it isn't this year). Use only the facts given. Every $ figure, %, date, and case number must come from the facts exactly; never add, total, or estimate numbers.
Link every account name to its url. Reply with the message text only."""

ROLE_GUIDE = {
    "rep": """Reader: {reader}, an account rep. Open with one bold line: how many of their renewals need action and the
combined prior ARR (use only totals given in the facts; if none is given, give the count only). Then one bullet per renewal:
"🔴|🟡|🟢 <url|Account> · $ARR · renews <date>", then on the next lines "_Why:_ <signals in plain words>" and
"_Do:_ <one concrete next step>". Add ⚠️ and say so plainly when rep_vs_evidence is set.
If a renewal has an outreach_draft, add a line "📧 <draft url|Customer email to <to_name> is drafted>: review and send it from Gmail"
(only once per account, on its first renewal).
If there are no renewals, write one friendly line saying nothing needs their attention today.""",
    "manager": """Reader: {reader}, a sales manager. Open with one bold line: renewals needing action across the team.
Then a short section per rep (bold rep name), one bullet per renewal: "🔴|🟡|🟢 <url|Account> · $ARR · renews <date>: <main reason>".
End with a "*Coaching:*" line for any ⚠️ rep_vs_evidence gaps (which rep, which account, what to ask them). Omit it if none.""",
    "cro_revops": """Readers: {reader}, the CRO and the RevOps lead. Executive summary, no deal-level detail beyond the top 3.
One bold line per quarter: "$ at risk (count renewals) · hidden risk $X · unsupported flags $Y" using the totals given.
Then "*What changed:*" bullets (or "No changes since the last brief", or "First brief: baseline set" if baseline is true).
Then "*Top 3 at risk:*" one bullet each: "<url|Account> · $ARR · rep · one-phrase reason".
If on_track is not empty, end with "*On track:*" one bullet each: "🟢 <url|Account> · $ARR · renews <date> · <its strengths, a few words each>".
Show only the renewals in on_track; never pick others.""",
    "cs_leader": """Reader: {reader}, VP Customer Success. Only what CS can fix: low or falling license usage and open escalations.
Open with one bold line: how many accounts need CS help. Then one bullet per renewal:
"<url|Account> · renews <date> · <usage % and/or case numbers>", then "_Do:_ <the CS action>".""",
}


def _facts(packet: dict) -> dict:
    keep = ("account", "rep", "quarter", "band", "prior_arr", "expected_amount", "renewal_date", "stage",
            "rep_status", "rep_vs_evidence", "url", "outreach_draft")
    if packet["role"] != "rep":
        keep = keep[:-1]  # only reps get the customer email draft link
    slim = lambda r: {**{k: r[k] for k in keep if k in r}, "signals": [s["detail"] for s in r["signals"]]}
    out = {k: v for k, v in packet.items() if k not in ("items", "by_rep", "channel", "on_track")}
    if packet.get("on_track"):
        out["on_track"] = [{"account": r["account"], "quarter": r["quarter"], "prior_arr": r["prior_arr"],
                            "renewal_date": r["renewal_date"], "url": r["url"],
                            "strengths": [s["detail"] for s in r["strengths"]]} for r in packet["on_track"]]
    out["renewals"] = [slim(r) for r in packet["items"]]
    if packet["role"] == "rep" and packet["items"]:
        out["combined_prior_arr"] = sum(r["prior_arr"] or 0 for r in packet["items"])
    if packet["role"] == "manager" and packet["items"]:
        out["combined_prior_arr"] = sum(r["prior_arr"] or 0 for r in packet["items"])
    return out


def prompt_for(packet: dict) -> str:
    return (f"{ROLE_GUIDE[packet['role']].format(reader=packet['reader'])}\n\n{STYLE}\n\n"
            f"Facts (JSON):\n{json.dumps(_facts(packet), indent=1, default=str)}")


def check(text: str, packet: dict, all_accounts: list[str], known_cases: set) -> list[tuple[str, bool, str]]:
    """Fact-check one message against the packet it was written from."""
    facts = _facts(packet)
    changed = packet.get("changed_accounts", {})
    on_track = packet.get("on_track", [])
    mine = {r["account"] for r in packet["items"] + on_track} | set(changed)
    out = []
    missing = [a for a in mine if a not in text]
    out.append(("mentions every renewal routed to this reader", not missing, f"missing: {missing}" if missing else ""))
    leaked = [a for a in all_accounts if a not in mine and re.search(rf"\b{re.escape(a)}\b", text)]
    out.append(("no accounts that belong to someone else", not leaked, f"leaked: {leaked}" if leaked else ""))
    urls = [r["url"] for r in packet["items"] + on_track]
    nolink = [r["account"] for r in packet["items"] + on_track if r["url"] not in text]
    out.append(("every account is linked to Salesforce", not nolink, f"no link: {nolink}" if nolink else ""))
    allowed = set(urls) | {u for u in packet.get("changed_account_urls", {}).values() if u} | {
        r["outreach_draft"]["url"] for r in packet["items"] if r.get("outreach_draft", {}).get("url")}
    made_up = [u for u in re.findall(r"<(https?://[^|>]+)\|", text) if u not in allowed]
    out.append(("no made-up links", not made_up, f"not provided: {made_up}" if made_up else ""))

    blob = json.dumps(facts, default=str)
    known_money = {float(x) for x in re.findall(r'"(?:prior_arr|expected_amount|combined_prior_arr)": ([\d.]+)', blob)}
    for r in on_track:  # e.g. "Expected $650,000 vs prior ARR $589,500"
        for s in r["strengths"]:
            for num, suf in MONEY.findall(s["detail"]):
                known_money.add(float(num.replace(",", "")) * ({"k": 1e3, "m": 1e6}.get(suf.lower(), 1) if suf else 1))
        if r.get("prior_arr"):
            known_money.add(float(r["prior_arr"]))
    known_money |= {float(x) for x in re.findall(r"([\d.]+)", " ".join(
        str(v) for q in packet.get("totals", {}).values() for k in q.values() for v in (k.values() if isinstance(k, dict) else [k])))}
    for r in packet["items"]:  # amounts quoted inside signal details, e.g. "Expected $293,000 vs prior ARR $440,500"
        for s in r["signals"]:
            for num, suf in MONEY.findall(s["detail"]):
                known_money.add(float(num.replace(",", "")) * ({"k": 1e3, "m": 1e6}.get(suf.lower(), 1) if suf else 1))
        if r.get("prior_arr") and r.get("expected_amount") is not None:
            known_money.add(abs(r["prior_arr"] - r["expected_amount"]))
    known_money |= {float(v) for v in changed.values()} | {float(packet.get("new_at_risk_arr") or 0)}
    known_money.add(0.0)
    bad = []
    for num, suf in MONEY.findall(text):
        mult = {"k": 1e3, "m": 1e6}.get(suf.lower(), 1) if suf else 1
        dec = len(num.split(".")[1]) if "." in num else 0
        v, tol = float(num.replace(",", "")) * mult, 0.5 * mult / 10 ** dec + 1e-6
        if not any(abs(v - k) <= tol for k in known_money):
            bad.append(f"${num}{suf}")
    out.append(("every $ figure is real", not bad, f"not in facts: {bad}" if bad else ""))

    known_pct = {float(p) for p in PERCENT.findall(blob)} | RUBRIC_PERCENTS
    bad_pct = [p for p in PERCENT.findall(text) if not any(abs(float(p) - k) <= 1 for k in known_pct)]
    out.append(("every % is real", not bad_pct, f"not in facts: {bad_pct}" if bad_pct else ""))
    bad_cases = [c for c in CASE_NO.findall(text) if c not in known_cases]
    out.append(("every case number is real", not bad_cases, f"not found: {bad_cases}" if bad_cases else ""))
    drafts = {r["outreach_draft"]["url"] for r in packet["items"]
              if packet["role"] == "rep" and r.get("outreach_draft", {}).get("url")}
    nodraft = [u for u in drafts if u not in text]
    out.append(("links every customer email draft", not nodraft, f"missing {len(nodraft)} draft link(s)" if nodraft else ""))
    return out


def write_all(packets: list[dict], all_accounts: list[str], known_cases: set, model=None) -> list[dict]:
    """Write and fact-check every reader's message in parallel. Returns packets with text, checks, ok, cost."""
    def one(p):
        run = ask_claude(prompt_for(p), model, use_tools=False)
        text = run["answer"].strip()
        checks = check(text, p, all_accounts, known_cases)
        return {**p, "text": text, "checks": checks, "ok": all(c[1] for c in checks), "cost": run["cost"]}
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(one, packets))
