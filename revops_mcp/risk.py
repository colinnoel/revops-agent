"""Renewal risk scoring: the rules from docs/risk-rubric.md, in code.

Every renewal starts at 0. Each warning sign found in Salesforce adds points.
40+ = At Risk, 20-39 = Watch, under 20 = Healthy. The rep's Renewal_Status__c
is NOT used in the score. It is only compared against the score afterwards.

Strengths are the opposite: positive evidence (high usage, recent contact, ...). They never change
the score. They explain why a renewal is on track, and pick the On Track examples worth showing.
"""
import datetime as dt
from dataclasses import dataclass, asdict

from salesforce import Salesforce, soql_ids, soql_str

# ---- The rubric (keep in sync with docs/risk-rubric.md) ----
POINTS = {
    "PAST_DUE": 30,       # renewal date has passed, opp still open
    "SLIPPING": 20,       # renewal date still ahead, but close date is after it
    "DOWNSELL": 20,       # expected amount at least 10% below prior ARR
    "LOW_USAGE": 20,      # license utilization under 50% over the last 30 days
    "CHAMPION_LEFT": 15,  # a Champion contact role on this renewal or its original deal has left the company
    "BUYER_LEFT": 15,     # an Economic Buyer contact role on this renewal or its original deal has left the company
    "ESCALATIONS": 15,    # at least one open High-priority case
    "GONE_QUIET": 10,     # no completed activity in the last 30 days
    "STALLED": 10,        # due within 60 days and still in an early renewal stage
    "USAGE_FALLING": 10,  # 30-day usage at least 15 points below the 180-day figure
    "ONE_CONTACT": 10,  # at most one active contact on the renewal (unless that's because the champion left)
}
AT_RISK, WATCH = 40, 20
DOWNSELL_THRESHOLD = 0.9
LOW_USAGE_PCT = 50
USAGE_DROP_POINTS = 15
QUIET_DAYS = 30
STALLED_DAYS = 60
EARLY_STAGES = ("Renewal Planning", "Value Review")  # before the renewal quote goes out
DEMO_FILTER = "Data_Source__c = 'Demo Data'"
# Data provider alerts (Task Type 'Account Event') are news about the company, not contact with the customer:
# they never count as activity (GONE_QUIET, RECENT_TOUCH). SOQL's != keeps Tasks with no Type.
NOT_AN_EVENT = "Type != 'Account Event'"
USAGE_WINDOWS = (30, 90, 180)  # License_Utilization_<n>d__c; 30 days is the one that's scored

# ---- Strengths: positive evidence, shown but not scored (docs/risk-rubric.md) ----
HIGH_USAGE_PCT = 80
RECENT_TOUCH_DAYS = 14
EXPANSION_THRESHOLD = 1.05
LATE_STAGES = ("Renewal Quote", "Negotiation")  # the renewal quote has gone out
ON_TRACK_MIN_STRENGTHS = 3
ON_TRACK_PICKS = 2


@dataclass
class Signal:
    code: str
    points: int
    detail: str


@dataclass
class Strength:
    code: str
    detail: str


def usage_text(ctx: dict) -> str:
    """'31% of licenses in use over the last 30 days (90 days: 45%, 180 days: 62%)': the score uses 30 days,
    the longer windows show whether usage is falling or rising."""
    longer = [f"{n} days: {ctx[f'usage_{n}d']:.0f}%" for n in USAGE_WINDOWS[1:] if ctx.get(f"usage_{n}d") is not None]
    return (f"{ctx['utilization']:.0f}% of licenses in use over the last 30 days"
            + (f" ({', '.join(longer)})" if longer else ""))


def band(score: int) -> str:
    return "At Risk" if score >= AT_RISK else "Watch" if score >= WATCH else "Healthy"


def money(x) -> str:
    return f"${x:,.0f}"


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------
def fiscal_quarter(day: dt.date, fy_start_month: int, offset: int = 0) -> tuple[dt.date, dt.date]:
    """Start/end of the fiscal quarter containing `day` (offset=1 gives the next quarter).
    Uses the org's standard fiscal year start month (custom fiscal years aren't supported)."""
    def first_of_month(d: dt.date, shift: int) -> dt.date:
        i = d.year * 12 + d.month - 1 + shift
        return dt.date(i // 12, i % 12 + 1, 1)

    months_into_quarter = ((day.month - fy_start_month) % 12) % 3
    start = first_of_month(day, -months_into_quarter + 3 * offset)
    end = first_of_month(start, 3) - dt.timedelta(days=1)
    return start, end


# ---------------------------------------------------------------------------
# Scoring one renewal (pure function: no Salesforce calls, easy to test)
# ---------------------------------------------------------------------------
def score_renewal(opp: dict, ctx: dict, as_of: dt.date) -> list[Signal]:
    """opp: Opportunity record. ctx: context for this renewal (utilization, champions_left, escalations, last_activity)."""
    sig = []
    renewal_date = dt.date.fromisoformat(opp["Contract_Start_Date__c"])
    close = dt.date.fromisoformat(opp["CloseDate"])
    days_to = (renewal_date - as_of).days

    if renewal_date < as_of:
        sig.append(Signal("PAST_DUE", POINTS["PAST_DUE"],
                          f"Renewal date {renewal_date} passed {-days_to} days ago and the renewal is still open"))
    elif close > renewal_date:
        sig.append(Signal("SLIPPING", POINTS["SLIPPING"],
                          f"Close date {close} is {(close - renewal_date).days} days after the renewal date {renewal_date}; "
                          "the customer would lapse"))

    prior, amount = opp.get("Prior_ARR__c"), opp.get("Amount")
    if prior and amount is not None and amount <= DOWNSELL_THRESHOLD * prior:
        sig.append(Signal("DOWNSELL", POINTS["DOWNSELL"],
                          f"Expected {money(amount)} vs prior ARR {money(prior)} ({(amount - prior) / prior:+.0%})"))

    util = ctx.get("utilization")
    if util is not None and util < LOW_USAGE_PCT:
        sig.append(Signal("LOW_USAGE", POINTS["LOW_USAGE"], f"Only {usage_text(ctx)}"))

    if ctx.get("champions_left"):
        who = "; ".join(f"{c['Name']} ({c.get('Title') or 'no title'})" for c in ctx["champions_left"])
        sig.append(Signal("CHAMPION_LEFT", POINTS["CHAMPION_LEFT"],
                          f"Champion left the company: {who}; no other Champion on this renewal"
                          if not ctx.get("active_champions") else f"A champion left the company: {who}"))

    u180 = ctx.get("usage_180d")
    if util is not None and u180 is not None and util <= u180 - USAGE_DROP_POINTS:
        sig.append(Signal("USAGE_FALLING", POINTS["USAGE_FALLING"],
                          f"License use fell from {u180:.0f}% (180 days) to {util:.0f}% (last 30 days)"))

    if ctx.get("buyers_left"):
        who = "; ".join(f"{c['Name']} ({c.get('Title') or 'no title'})" for c in ctx["buyers_left"])
        sig.append(Signal("BUYER_LEFT", POINTS["BUYER_LEFT"], f"Economic buyer left the company: {who}"))

    active = ctx.get("active_contacts")
    if active is not None and len(active) <= 1 and not ctx.get("champions_left"):
        sig.append(Signal("ONE_CONTACT", POINTS["ONE_CONTACT"],
                          f"Only one active contact on the renewal: {active[0]['Name']} ({active[0].get('Title') or 'no title'})"
                          if active else "No active contacts on the renewal"))

    if ctx.get("escalations"):
        cases = ctx["escalations"]
        names = "; ".join(f"#{c['CaseNumber']} {c['Subject']} ({c['Status']})" for c in cases)
        sig.append(Signal("ESCALATIONS", POINTS["ESCALATIONS"], f"{len(cases)} open High-priority case(s): {names}"))

    last = ctx.get("last_activity")
    if last is None:
        sig.append(Signal("GONE_QUIET", POINTS["GONE_QUIET"], "No completed activity in the last year"))
    elif (as_of - last).days > QUIET_DAYS:
        sig.append(Signal("GONE_QUIET", POINTS["GONE_QUIET"],
                          f"Last completed activity {last} ({(as_of - last).days} days ago)"))

    stage = opp["StageName"]
    if days_to <= STALLED_DAYS and stage in EARLY_STAGES:
        when = f"{days_to} days to renewal" if days_to >= 0 else f"{-days_to} days past renewal"
        sig.append(Signal("STALLED", POINTS["STALLED"], f"Still in '{stage}' with {when}"))

    return sorted(sig, key=lambda s: -s.points)


def find_strengths(opp: dict, ctx: dict, as_of: dt.date) -> list[Strength]:
    """Positive evidence for one renewal. Same inputs as score_renewal; never changes the score."""
    out = []
    util = ctx.get("utilization")
    if util is not None and util >= HIGH_USAGE_PCT:
        out.append(Strength("HIGH_USAGE", usage_text(ctx)))
    last = ctx.get("last_activity")
    if last is not None and (as_of - last).days <= RECENT_TOUCH_DAYS:
        what = ctx.get("last_activity_subject") or "Completed activity"
        out.append(Strength("RECENT_TOUCH", f"{what} on {last} ({(as_of - last).days} days ago)"))
    if ctx.get("active_champions") and not ctx.get("champions_left"):
        who = "; ".join(f"{c['Name']} ({c.get('Title') or 'no title'})" for c in ctx["active_champions"])
        out.append(Strength("CHAMPION_ENGAGED", f"Champion still on the renewal: {who}"))
    if opp["StageName"] in LATE_STAGES:
        out.append(Strength("QUOTE_OUT", f"Renewal quote is out (stage: {opp['StageName']})"))
    prior, amount = opp.get("Prior_ARR__c"), opp.get("Amount")
    if prior and amount is not None and amount >= EXPANSION_THRESHOLD * prior:
        out.append(Strength("EXPANDING", f"Expected {money(amount)} vs prior ARR {money(prior)} ({(amount - prior) / prior:+.0%})"))
    return out


def on_track_picks(rows: list[dict]) -> list[dict]:
    """The On Track renewals worth showing: no warning signs at all, the rep agrees, and at least
    ON_TRACK_MIN_STRENGTHS strengths. Biggest ARR first, at most ON_TRACK_PICKS."""
    ok = [r for r in rows if r["score"] == 0 and r["rep_status"] == "On Track"
          and len(r["strengths"]) >= ON_TRACK_MIN_STRENGTHS]
    return sorted(ok, key=lambda r: (-(r["prior_arr"] or 0), r["renewal_date"]))[:ON_TRACK_PICKS]


# ---------------------------------------------------------------------------
# Loading from Salesforce
# ---------------------------------------------------------------------------
RENEWAL_FIELDS = ("Id, Name, Demo_External_Id__c, AccountId, Account.Name, Account.Segment__c, "
                  "Account.License_Utilization_30d__c, Account.License_Utilization_90d__c, Account.License_Utilization_180d__c, "
                  "Account.Demo_Rep__c, Owner.Name, Owner.Manager.Name, StageName, CloseDate, Amount, Prior_ARR__c, "
                  "Contract_Start_Date__c, Renewal_Status__c, NextStep, Description, Original_Opportunity__c, "
                  "Original_Opportunity__r.Name")


def _account_context(sf: Salesforce, opps: list[dict], as_of: dt.date) -> dict:
    acc_ids = sorted({o["AccountId"] for o in opps})
    ctx = {a: {"escalations": [], "last_activity": None, "last_activity_subject": None} for a in acc_ids}
    for o in opps:
        acc = o["Account"]
        ctx[o["AccountId"]]["utilization"] = acc["License_Utilization_30d__c"]
        for n in USAGE_WINDOWS[1:]:
            ctx[o["AccountId"]][f"usage_{n}d"] = acc[f"License_Utilization_{n}d__c"]
    if not acc_ids:
        return ctx
    for c in sf.query(f"SELECT AccountId, CaseNumber, Subject, Status FROM Case WHERE IsClosed = false "
                      f"AND Priority = 'High' AND AccountId IN {soql_ids(acc_ids)} ORDER BY CreatedDate"):
        ctx[c["AccountId"]]["escalations"].append(c)
    # Newest completed task per account (Task.ActivityDate can't be MAX()-ed in SOQL, so sort and take the first)
    since = as_of - dt.timedelta(days=365)
    for t in sf.query(f"SELECT AccountId, ActivityDate, Subject FROM Task WHERE Status = 'Completed' AND {NOT_AN_EVENT} "
                      f"AND ActivityDate >= {since.isoformat()} AND ActivityDate <= {as_of.isoformat()} "
                      f"AND AccountId IN {soql_ids(acc_ids)} ORDER BY ActivityDate DESC, Subject"):
        if ctx[t["AccountId"]]["last_activity"] is None:
            ctx[t["AccountId"]]["last_activity"] = dt.date.fromisoformat(t["ActivityDate"])
            ctx[t["AccountId"]]["last_activity_subject"] = t["Subject"]
    return ctx


def _champions(sf: Salesforce, opps: list[dict]) -> dict:
    """Contact roles for each renewal, from the renewal itself and the original deal it renews.
    Returns {renewal Id: {"left": champions who left the company, "active": champions still named on the renewal,
    "buyers_left": economic buyers who left, "contacts": active people with any role on the renewal}}."""
    deal_ids = {o["Id"] for o in opps} | {o["Original_Opportunity__c"] for o in opps if o.get("Original_Opportunity__c")}
    by_deal = {}
    if deal_ids:
        for r in sf.query(f"SELECT OpportunityId, Role, ContactId, Contact.Name, Contact.Title, Contact.Left_Company__c "
                          f"FROM OpportunityContactRole WHERE OpportunityId IN {soql_ids(sorted(deal_ids))} "
                          "ORDER BY Contact.Name"):
            by_deal.setdefault(r["OpportunityId"], []).append(r)
    person = lambda r: {"Name": r["Contact"]["Name"], "Title": r["Contact"]["Title"]}
    gone = lambda r: bool(r["Contact"]["Left_Company__c"])
    out = {}
    for o in opps:
        on_renewal = by_deal.get(o["Id"], [])
        both = on_renewal + by_deal.get(o.get("Original_Opportunity__c"), [])
        left_with = lambda role: list({r["ContactId"]: person(r) for r in both if r["Role"] == role and gone(r)}.values())
        out[o["Id"]] = {
            "left": left_with("Champion"),
            "active": [person(r) for r in on_renewal if r["Role"] == "Champion" and not gone(r)],
            "buyers_left": left_with("Economic Buyer"),
            "contacts": list({r["ContactId"]: person(r) for r in on_renewal if not gone(r)}.values()),
        }
    return out


def _context_for(o: dict, acc_ctx: dict, champs: dict) -> dict:
    c = champs.get(o["Id"], {"left": [], "active": [], "buyers_left": [], "contacts": None})
    return {**acc_ctx[o["AccountId"]], "champions_left": c["left"], "active_champions": c["active"],
            "buyers_left": c["buyers_left"], "active_contacts": c["contacts"]}


def _disagreement(rep_status: str, b: str):
    rep_at_risk = (rep_status or "").startswith("At Risk")
    if not rep_at_risk and b == "At Risk":
        return "hidden_risk: rep says On Track, evidence says At Risk"
    if rep_at_risk and b == "Healthy":
        return "unsupported_flag: rep says At Risk, no evidence found"
    return None


def _row(sf, o, signals, strengths=()):
    score = sum(s.points for s in signals)
    b = band(score)
    return {
        "renewal": o["Name"], "account": o["Account"]["Name"], "segment": o["Account"]["Segment__c"],
        "owner": o["Owner"]["Name"],
        # the rep: the demo team's fictional rep if set, otherwise the record owner (real org)
        "rep": o["Account"].get("Demo_Rep__c") or o["Owner"]["Name"],
        "owner_manager": (o["Owner"].get("Manager") or {}).get("Name"), "renewal_date": o["Contract_Start_Date__c"], "close_date": o["CloseDate"],
        "stage": o["StageName"], "prior_arr": o["Prior_ARR__c"], "expected_amount": o["Amount"],
        "rep_status": o["Renewal_Status__c"], "score": score, "band": b,
        "signals": [asdict(s) for s in signals], "strengths": [asdict(s) for s in strengths],
        "rep_vs_evidence": _disagreement(o["Renewal_Status__c"], b),
        "salesforce_id": o["Id"], "account_id": o["AccountId"], "demo_id": o.get("Demo_External_Id__c"),
        "url": sf.record_url(o["Id"]),
    }


def _flag_total(rows, kind):
    sel = [r for r in rows if (r["rep_vs_evidence"] or "").startswith(kind)]
    return {"count": len(sel), "prior_arr": sum(r["prior_arr"] or 0 for r in sel),
            "accounts": [r["account"] for r in sel]}


def assess_renewals(sf: Salesforce, period: str = "this_quarter", as_of: dt.date | None = None,
                    segment: str | None = None, demo_only: bool = True) -> dict:
    """Score open renewals in a period. Periods:
    this_quarter = renewal date on/before the end of the current fiscal quarter (includes past due),
    next_quarter = renewal date within the next fiscal quarter, all_open = every open renewal."""
    as_of = as_of or dt.date.today()
    fy_start = sf.query("SELECT FiscalYearStartMonth FROM Organization")[0]["FiscalYearStartMonth"]
    where = ["Type = 'Renewal'", "IsClosed = false"]
    if demo_only:
        where.append(DEMO_FILTER)
    if segment:
        where.append(f"Account.Segment__c = {soql_str(segment)}")
    if period == "this_quarter":
        start, end = fiscal_quarter(as_of, fy_start)
        where.append(f"Contract_Start_Date__c <= {end.isoformat()}")
        label = f"{start} to {end} (plus any past-due renewals)"
    elif period == "next_quarter":
        start, end = fiscal_quarter(as_of, fy_start, offset=1)
        where.append(f"Contract_Start_Date__c >= {start.isoformat()} AND Contract_Start_Date__c <= {end.isoformat()}")
        label = f"{start} to {end}"
    elif period == "all_open":
        label = "all open renewals"
    else:
        raise ValueError("period must be this_quarter, next_quarter or all_open")

    opps = sf.query(f"SELECT {RENEWAL_FIELDS} FROM Opportunity WHERE {' AND '.join(where)} "
                    "ORDER BY Contract_Start_Date__c")
    ctx, champs = _account_context(sf, opps, as_of), _champions(sf, opps)
    rows = []
    for o in opps:
        c = _context_for(o, ctx, champs)
        rows.append(_row(sf, o, score_renewal(o, c, as_of), find_strengths(o, c, as_of)))
    rows.sort(key=lambda r: (-r["score"], -(r["prior_arr"] or 0)))
    picks = on_track_picks(rows)
    for r in rows:
        r["on_track_pick"] = r in picks

    def total(b):
        sel = [r for r in rows if r["band"] == b]
        return {"count": len(sel), "prior_arr": sum(r["prior_arr"] or 0 for r in sel)}
    return {
        "as_of": as_of.isoformat(), "period": label, "scope": "demo data only" if demo_only else "all records",
        "summary": {"renewals": len(rows), "at_risk": total("At Risk"), "watch": total("Watch"),
                    "healthy": total("Healthy"),
                    "rep_vs_evidence_disagreements": sum(1 for r in rows if r["rep_vs_evidence"]),
                    # the gap between what reps report and what the data shows, in dollars
                    "hidden_risk": _flag_total(rows, "hidden_risk"),
                    "unsupported_flags": _flag_total(rows, "unsupported_flag")},
        "rubric": "docs/risk-rubric.md: At Risk >= 40 points, Watch 20-39, Healthy < 20",
        # On Track examples to show, with their strengths (code picks them; see on_track_picks)
        "on_track": [{k: r[k] for k in ("account", "prior_arr", "renewal_date", "rep", "strengths", "url")}
                     for r in picks],
        "renewals": rows,
    }


def renewal_detail(sf: Salesforce, ref: str, as_of: dt.date | None = None, demo_only: bool = True) -> dict:
    """Score + supporting evidence for one renewal. `ref` = Salesforce Id, demo id, or part of the name/account."""
    as_of = as_of or dt.date.today()
    where = ["Type = 'Renewal'"] + ([DEMO_FILTER] if demo_only else [])
    ref = ref.strip()
    if ref.startswith("006") and len(ref) in (15, 18):  # a Salesforce Opportunity Id
        match = f"Id = {soql_str(ref)}"
    else:
        like = soql_str(f"%{ref}%")
        match = f"(Demo_External_Id__c = {soql_str(ref)} OR Name LIKE {like} OR Account.Name LIKE {like})"
    opps = sf.query(f"SELECT {RENEWAL_FIELDS}, IsClosed FROM Opportunity WHERE {' AND '.join(where)} AND {match} "
                    "ORDER BY IsClosed, Contract_Start_Date__c")
    open_opps = [o for o in opps if not o["IsClosed"]]
    if not opps:
        return {"error": f"No renewal matched '{ref}'"}
    if not open_opps:
        return {"error": f"'{ref}' matched only closed renewals; scoring applies to open renewals",
                "closed_matches": [{"renewal": o["Name"], "stage": o["StageName"], "status": o["Renewal_Status__c"]}
                                   for o in opps]}
    o = open_opps[0]  # soonest renewal date; others are listed so nothing is silently hidden
    others = [{"renewal": x["Name"], "renewal_date": x["Contract_Start_Date__c"], "salesforce_id": x["Id"]}
              for x in open_opps[1:]]
    acc = o["AccountId"]
    ctx = _context_for(o, _account_context(sf, [o], as_of), _champions(sf, [o]))
    result = _row(sf, o, score_renewal(o, ctx, as_of), find_strengths(o, ctx, as_of))
    result["as_of"] = as_of.isoformat()
    if others:
        result["other_open_renewals_matching"] = others
    result["rep_notes"] = {"description": o.get("Description"), "next_step": o.get("NextStep")}
    result["original_deal"] = (o.get("Original_Opportunity__r") or {}).get("Name")
    result["evidence"] = {
        "open_cases": sf.query(f"SELECT CaseNumber, Subject, Priority, Status, CreatedDate FROM Case "
                               f"WHERE AccountId = {soql_str(acc)} AND IsClosed = false ORDER BY Priority, CreatedDate"),
        "recent_activity": sf.query(f"SELECT Subject, Status, ActivityDate FROM Task WHERE AccountId = {soql_str(acc)} "
                                    f"AND {NOT_AN_EVENT} AND ActivityDate <= {as_of.isoformat()} "
                                    "ORDER BY ActivityDate DESC LIMIT 5"),
        # data provider alerts from the last two years (acquired, layoffs, new executive, funding)
        "account_events": sf.query(f"SELECT Subject, Event_Type__c, ActivityDate, Description FROM Task "
                                   f"WHERE AccountId = {soql_str(acc)} AND Type = 'Account Event' "
                                   f"AND ActivityDate <= {as_of.isoformat()} "
                                   f"AND ActivityDate >= {(as_of - dt.timedelta(days=730)).isoformat()} "
                                   "ORDER BY ActivityDate DESC"),
        "contact_roles": [
            {"deal": "this renewal" if r["OpportunityId"] == o["Id"] else "original deal", "role": r["Role"],
             "name": r["Contact"]["Name"], "title": r["Contact"]["Title"],
             "left_company": r["Contact"]["Left_Company__c"]}
            for r in sf.query(f"SELECT OpportunityId, Role, Contact.Name, Contact.Title, Contact.Left_Company__c "
                              f"FROM OpportunityContactRole WHERE OpportunityId IN "
                              f"{soql_ids([x for x in (o['Id'], o.get('Original_Opportunity__c')) if x])} "
                              "ORDER BY IsPrimary DESC, Role")],
        "license_utilization_pct": {f"last_{n}_days": o["Account"][f"License_Utilization_{n}d__c"] for n in USAGE_WINDOWS},
    }
    for recs in result["evidence"].values():
        if isinstance(recs, list):
            for r in recs:
                r.pop("attributes", None)
    return result
