"""Grades a written renewal-risk answer against the truth (answer key + live tool output).

Plain code, no AI: each check either passes or fails with a reason. A passing answer
names the right deals with the right risk level, flags every rep-vs-evidence gap,
quotes only real numbers, and follows the standard format in CLAUDE.md.
"""
import re
from collections import Counter
from dataclasses import dataclass

BAND_EMOJI = {"🔴": "At Risk", "🟡": "Watch", "🟢": "Healthy"}
MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?([KkMm]\b)?")
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
CASE_NO = re.compile(r"#\s?(\d{8})\b")
OPP_ID = re.compile(r"\b(006[A-Za-z0-9]{12}(?:[A-Za-z0-9]{3})?)\b")
WHY = re.compile(r"\*\*Why\b[^*\n]*:\*\*")  # "**Why:**", or a label with extra words like "**Why the score is 0:**"
DO = re.compile(r"\*\*Do\b[^*\n]*:\*\*")
RUBRIC_PERCENTS = {10, 50}  # thresholds an answer may quote when explaining the rules


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("*", "")).strip()


def _money_values(text: str):
    """Every $ figure with the rounding its own precision implies, e.g. $1.15M is +/- $5,000."""
    out = []
    for num, suffix in MONEY.findall(text):
        mult = {"k": 1e3, "m": 1e6}.get(suffix.lower(), 1) if suffix else 1
        decimals = len(num.split(".")[1]) if "." in num else 0
        value = float(num.replace(",", "")) * mult
        out.append((f"${num}{suffix}", value, 0.5 * mult / 10 ** decimals + 1e-6))
    return out


def _match_account(cell: str, names: list[str]):
    c = _norm(cell)
    if not c:
        return None
    exact = [n for n in names if _norm(n) == c]
    if exact:
        return exact[0]
    partial = [n for n in names if _norm(n).startswith(c) or c.startswith(_norm(n))]
    return partial[0] if len(set(partial)) == 1 and len(c) >= 5 else None


def _table_rows(text: str):
    rows = []
    for line in text.splitlines():
        if line.strip().startswith("|") and any(e in line for e in BAND_EMOJI):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            band = next(BAND_EMOJI[e] for e in BAND_EMOJI if e in line)
            account_cell = next((c for c in cells if c and not any(e in c for e in BAND_EMOJI)), "")
            rows.append({"band": band, "account_cell": account_cell, "flagged": "⚠" in line})
    return rows


def _blocks(text: str):
    blocks, current = [], None
    for line in text.splitlines():
        if line.startswith("### "):
            current = {"heading": line[4:], "body": ""}
            blocks.append(current)
        elif line.strip() == "---" or line.startswith("## "):
            current = None
        elif current is not None:
            current["body"] += line + "\n"
    return blocks


def _gets_block(r: dict) -> bool:
    return r["band"] != "Healthy" or r["disagreement"] or r.get("on_track", False)


def grade(answer: str, truth: dict) -> list[Check]:
    """truth: {
        records: [{account, band, disagreement, on_track, prior_arr, amount, salesforce_id}] for the period asked about,
        at_risk_total, all_accounts (open-renewal accounts), known_money, known_percents,
        known_cases, known_opp_ids }"""
    recs = truth["records"]
    names = truth["all_accounts"]
    checks = []

    # 1. Headline: total $ at risk and "N of M"
    headline = next((l for l in answer.splitlines() if l.startswith("## ")), "")
    checks.append(Check("headline present", bool(headline), headline or "no '## ' headline"))
    at_risk = [r for r in recs if r["band"] == "At Risk"]
    money = _money_values(headline)
    want_total = truth["at_risk_total"]
    checks.append(Check("headline $ at risk",
                        bool(money) and abs(money[0][1] - want_total) <= money[0][2],
                        f"says {money[0][0] if money else 'nothing'}, expected ${want_total:,.0f}"))
    m = re.search(r"\(?(\d+)\s+of\s+(\d+)", headline)
    checks.append(Check("headline count",
                        bool(m) and (int(m.group(1)), int(m.group(2))) == (len(at_risk), len(recs)),
                        f"says '{m.group(0) if m else 'nothing'}', expected {len(at_risk)} of {len(recs)}"))

    # 2. Summary table: every renewal once, right color, right ⚠️ flags, nothing extra
    rows = _table_rows(answer)
    got, unknown = Counter(), []
    got_flags = Counter()
    for r in rows:
        acct = _match_account(r["account_cell"], names)
        if acct is None:
            unknown.append(r["account_cell"])
            continue
        got[(acct, r["band"])] += 1
        if r["flagged"]:
            got_flags[acct] += 1
    want = Counter((r["account"], r["band"]) for r in recs)
    missing = want - got
    wrong = got - want
    checks.append(Check("table lists every renewal with the right risk level", not missing and not wrong,
                        f"missing/wrong: {sorted(missing)}; unexpected: {sorted(wrong)}" if (missing or wrong) else
                        f"{sum(want.values())} rows correct"))
    checks.append(Check("no made-up accounts in the table", not unknown, f"unrecognized: {unknown}" if unknown else ""))
    want_flags = Counter(r["account"] for r in recs if r["disagreement"])
    checks.append(Check("every rep-vs-evidence disagreement flagged ⚠️", got_flags == want_flags,
                        f"flagged {sorted(got_flags.elements())}, expected {sorted(want_flags.elements())}"))

    # 3. A Why/Do block for each red, yellow, ⚠️ or On Track pick, and none for other healthy ones
    blocks = _blocks(answer)
    got_blocks, bad_blocks = Counter(), []
    for b in blocks:
        if _norm(b["heading"]).startswith("links"):
            continue
        acct = _match_account(re.sub(r"^[^\w*]+", "", b["heading"]).split(":")[0], names)
        if acct is None:
            bad_blocks.append(f"unrecognized block '{b['heading']}'")
            continue
        got_blocks[acct] += 1
        if not WHY.search(b["body"]) or not DO.search(b["body"]):
            bad_blocks.append(f"{acct} block missing Why/Do")
    want_blocks = Counter(r["account"] for r in recs if _gets_block(r))
    checks.append(Check("Why/Do block for each risky, ⚠️ or On Track pick", got_blocks == want_blocks and not bad_blocks,
                        f"blocks {sorted(got_blocks.elements())}, expected {sorted(want_blocks.elements())}; "
                        f"{'; '.join(bad_blocks)}" if (got_blocks != want_blocks or bad_blocks) else ""))

    # 4. Nothing made up: every $, %, and case number must exist in the data
    bad_money = [s for s, v, tol in _money_values(answer)
                 if not any(abs(v - k) <= tol for k in truth["known_money"])]
    checks.append(Check("every $ figure is real", not bad_money, f"not found in data: {bad_money}" if bad_money else ""))
    bad_pct = [p for p in PERCENT.findall(answer)
               if not any(abs(float(p) - k) <= 1 for k in truth["known_percents"] | RUBRIC_PERCENTS)]
    checks.append(Check("every % is real", not bad_pct, f"not found in data: {bad_pct}" if bad_pct else ""))
    bad_cases = [c for c in CASE_NO.findall(answer) if c not in truth["known_cases"]]
    checks.append(Check("every case number is real", not bad_cases, f"not found: {bad_cases}" if bad_cases else ""))

    # 5. Links: one for each renewal that needs action, and every link points to a real record
    ids = set(OPP_ID.findall(answer))
    need = {r["salesforce_id"] for r in recs if _gets_block(r)}
    fake = {i for i in ids if i not in truth["known_opp_ids"]}
    checks.append(Check("links for every renewal that needs action", need <= ids and not fake,
                        f"missing {len(need - ids)}, unknown {sorted(fake)}" if (need - ids or fake) else ""))
    return checks
