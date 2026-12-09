#!/usr/bin/env python3
"""
Generate and load a realistic B2B SaaS demo dataset into a Salesforce org.

  python3 scripts/demo-data/generate.py                 # wipe tagged data, regenerate, load
  python3 scripts/demo-data/generate.py --no-load       # only write CSVs
  python3 scripts/demo-data/generate.py --seed 7        # different (still deterministic) data
  python3 scripts/demo-data/generate.py --target-org other-alias
  python3 scripts/demo-data/generate.py --as-of 2026-11-10

Every record gets Data_Source__c = "Demo Data" and a stable Demo_External_Id__c
(DEMO-ACC-001, DEMO-CON-001-1, DEMO-OPP-0001, DEMO-REN-0001 ...). Loads are
upserts on that external id. Use wipe.py to delete everything tagged.

Requires the metadata in force-app/ (deploy with `sf project deploy start`)
and the RevOps_Demo_Data permission set assigned to the loading user.
"""
import argparse
import csv
import json
import datetime as dt
import os
import random
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
LOADED_AS_OF_FILE = os.path.join(OUT, "loaded_as_of.txt")  # line 1: as-of date, line 2: seed
TAG = "Demo Data"

SEGMENTS = {
    # name: (share of accounts, ARR range, employees range, contacts range, opps/account weight)
    "SMB":         (0.40, (8_000, 40_000),    (20, 200),        (2, 3), 1.6),
    "Mid-Market":  (0.36, (40_000, 160_000),  (200, 2_000),     (3, 4), 2.5),
    "Enterprise":  (0.24, (160_000, 650_000), (2_000, 40_000),  (4, 6), 3.4),
}
# Two record types, each with its own stages (force-app/.../businessProcesses)
OPEN_STAGES = [("Discovery", 8), ("Evaluation", 7), ("Proposal", 5), ("Negotiation", 4)]  # New Sale: (stage, weight)
RENEWAL_STAGES = ["Renewal Planning", "Value Review", "Renewal Quote", "Negotiation"]
EARLY_RENEWAL_STAGES = ("Renewal Planning", "Value Review")  # STALLED if due within 60 days and still here

NAME_A = ["Aster", "Bluefin", "Cobalt", "Driftwood", "Ember", "Fernhill", "Granite", "Harbor", "Ironleaf",
          "Juniper", "Kestrel", "Lumen", "Meridian", "Northpass", "Oakridge", "Pinecrest", "Quarry", "Redwater",
          "Saltmarsh", "Tidewell", "Upland", "Vantage", "Willowby", "Yellowpine", "Zephyr", "Brightpath",
          "Clearwater", "Duskline", "Evergale", "Foxglove", "Goldcrest", "Highmark", "Ivory Gate", "Lakeshore",
          "Moonridge", "Nettlefield", "Orchard", "Pebblebrook", "Riverbend", "Stonebridge", "Thornbury",
          "Silverline", "Copperfield", "Waypoint", "Halcyon", "Summit Ash", "Bramble", "Cinder", "Larkspur", "Mistral"]
NAME_B = {
    "Technology": ["Software", "Systems", "Labs", "Cloud"], "Healthcare": ["Health", "Medical Group", "Care Partners"],
    "Finance": ["Capital", "Financial", "Lending"], "Manufacturing": ["Manufacturing", "Industries", "Fabrication"],
    "Retail": ["Retail Co", "Outfitters", "Goods"], "Transportation": ["Logistics", "Freight", "Transit"],
    "Education": ["Learning", "Academy"], "Insurance": ["Insurance", "Mutual"], "Media": ["Media", "Studios"],
    "Energy": ["Energy", "Power"], "Telecommunications": ["Networks", "Telecom"], "Consulting": ["Advisors", "Consulting"],
}
INDUSTRY_W = {"Technology": 9, "Healthcare": 5, "Finance": 5, "Manufacturing": 5, "Retail": 4, "Transportation": 3,
              "Education": 2, "Insurance": 3, "Media": 2, "Energy": 2, "Telecommunications": 2, "Consulting": 3}
GEOS = [("San Francisco", "CA", "US"), ("Austin", "TX", "US"), ("New York", "NY", "US"), ("Chicago", "IL", "US"),
        ("Boston", "MA", "US"), ("Seattle", "WA", "US"), ("Denver", "CO", "US"), ("Atlanta", "GA", "US"),
        ("Toronto", "ON", "CA"), ("London", "", "GB"), ("Dublin", "", "IE"), ("Raleigh", "NC", "US")]
FIRST = ["Ava", "Ben", "Carmen", "Dev", "Elena", "Femi", "Grace", "Hiro", "Isla", "Jamal", "Kira", "Liam", "Maya",
         "Noah", "Olivia", "Priya", "Quinn", "Rafael", "Sofia", "Theo", "Uma", "Victor", "Wen", "Ximena", "Yusuf",
         "Zoe", "Aaron", "Bianca", "Caleb", "Dana", "Ethan", "Farah", "Gabe", "Hannah", "Ivan", "Jade", "Kofi", "Lena"]
LAST = ["Alvarez", "Brooks", "Chen", "Dubois", "Ellis", "Fischer", "Garcia", "Hughes", "Ibrahim", "Jensen", "Kim",
        "Lopez", "Morales", "Nakamura", "Okafor", "Patel", "Reyes", "Schmidt", "Takahashi", "Underwood", "Varga",
        "Walsh", "Xu", "Young", "Zimmerman", "Bennett", "Castillo", "Duarte", "Novak", "Osei", "Price", "Rossi"]
TITLES = [  # (title, the contact role this person usually plays on a deal)
    ("VP of Sales", "Economic Buyer"), ("Chief Revenue Officer", "Economic Buyer"),
    ("Director of Revenue Operations", "Champion"), ("Sales Operations Manager", "Champion"),
    ("CFO", "Economic Buyer"), ("IT Director", "Technical Buyer"), ("Head of Procurement", "Other"),
    ("Senior Sales Ops Analyst", "Business User"), ("VP of Customer Success", "Influencer"),
    ("Security Architect", "Technical Buyer")]
ADMIN_TITLE = "Platform Administrator"  # every customer has one: the day-to-day admin of our product
PRODUCTS = ["Platform", "Forecasting Add-on", "Analytics Suite", "Data Connectors", "Enterprise Bundle"]
COMPETITORS = ["Incumbent spreadsheet process", "Competitor A", "Competitor B", "In-house build", "Competitor C"]
LOSS_REASONS = ["Lost to competitor on price", "No decision / status quo", "Budget frozen", "Champion left company",
                "Missing integration requirement", "Timing - revisit next fiscal year"]
LEAD_SOURCES = [("Web", 4), ("Partner Referral", 2), ("Phone Inquiry", 1), ("Other", 2), ("Purchased List", 1)]


def wchoice(rng, pairs):
    return rng.choices([p for p, _ in pairs], weights=[w for _, w in pairs])[0]


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    days = [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return dt.date(y, m, min(d.day, days))


def round_amt(x):
    return int(round(x / 500.0) * 500)


def build(seed, today):
    rng = random.Random(seed)
    window_start = add_months(today, -18)
    accounts, contacts, opps, renewals = [], [], [], []

    # ---------- Accounts ----------
    seg_list = []
    for seg, (share, *_rest) in SEGMENTS.items():
        seg_list += [seg] * round(50 * share)
    seg_list = (seg_list + ["SMB"] * 50)[:50]
    rng.shuffle(seg_list)
    used = set()
    for i, seg in enumerate(seg_list, 1):
        ind = rng.choices(list(INDUSTRY_W), weights=list(INDUSTRY_W.values()))[0]
        while True:
            name = f"{rng.choice(NAME_A)} {rng.choice(NAME_B[ind])}"
            if name not in used:
                used.add(name)
                break
        _, arr_rng, emp_rng, con_rng, opp_w = SEGMENTS[seg]
        city, state, country = rng.choice(GEOS)
        emp = rng.randint(*emp_rng)
        slug = name.lower().replace(" ", "")
        accounts.append({
            "Demo_External_Id__c": f"DEMO-ACC-{i:03d}", "Name": name, "Segment__c": seg, "Industry": ind,
            "NumberOfEmployees": emp, "AnnualRevenue": round_amt(emp * rng.uniform(120_000, 350_000)),
            "BillingCity": city, "BillingStateCode": state, "BillingCountryCode": country,
            "Website": f"https://www.{slug}.example.com", "Phone": f"+1-555-{rng.randint(100,999)}-{rng.randint(1000,9999)}",
            "Type": "Prospect", "Rating": rng.choice(["Hot", "Warm", "Cold"]), "Data_Source__c": TAG,
            "_slug": slug, "_arr": arr_rng, "_opp_w": opp_w, "_contacts": [],
        })

    # ---------- Fictional reps (config/team.json): each account gets a rep who covers its segment ----------
    team = json.load(open(os.path.join(HERE, "..", "..", "config", "team.json")))
    turn = {}
    for a in accounts:
        reps = [r["name"] for r in team["reps"] if a["Segment__c"] in r["segments"]]
        a["Demo_Rep__c"] = reps[turn.get(a["Segment__c"], 0) % len(reps)]
        turn[a["Segment__c"]] = turn.get(a["Segment__c"], 0) + 1

    # ---------- Contacts ----------
    for a in accounts:
        lo, hi = SEGMENTS[a["Segment__c"]][3]
        titles = rng.sample(TITLES, rng.randint(lo, hi))
        for j, (title, role) in enumerate(titles, 1):
            fn, ln = rng.choice(FIRST), rng.choice(LAST)
            cid = f"DEMO-CON-{a['Demo_External_Id__c'][-3:]}-{j}"
            contacts.append({
                "Demo_External_Id__c": cid, "Account.Demo_External_Id__c": a["Demo_External_Id__c"],
                "FirstName": fn, "LastName": ln, "Title": title,
                "Email": f"{fn.lower()}.{ln.lower()}@{a['_slug']}.example.com",
                "Phone": f"+1-555-{rng.randint(100,999)}-{rng.randint(1000,9999)}",
                "LeadSource": wchoice(rng, LEAD_SOURCES), "Data_Source__c": TAG, "_role": role,
            })
            a["_contacts"].append((cid, role))

    # ---------- New business + expansion opportunities (~120) ----------
    target = 120
    weights = [a["_opp_w"] for a in accounts]
    counts = [1] * len(accounts)  # every account gets at least one
    while sum(counts) < target:
        counts[rng.choices(range(len(accounts)), weights=weights)[0]] += 1

    n = 0
    span = (today - window_start).days
    for a, cnt in zip(accounts, counts):
        # spread created/close dates across window; later opps on an account are expansions
        starts = sorted(rng.randint(0, span + 150) for _ in range(cnt))
        is_customer = False
        for k, offset in enumerate(starts):
            n += 1
            close = window_start + dt.timedelta(days=offset)
            lo, hi = a["_arr"]
            expansion = is_customer and k > 0
            amt = round_amt(rng.uniform(lo, hi) * (rng.uniform(0.2, 0.5) if expansion else 1))
            product = rng.choice(PRODUCTS[1:4]) if expansion else rng.choice(["Platform", "Enterprise Bundle", "Platform"])
            if close < today - dt.timedelta(days=21):
                won = rng.random() < (0.62 if expansion else 0.5)
                stage = "Closed Won" if won else "Closed Lost"
            elif close < today:
                # recently passed close date: mostly closed, a few slipped open deals
                r = rng.random()
                stage = "Closed Won" if r < 0.4 else "Closed Lost" if r < 0.6 else wchoice(rng, OPEN_STAGES[2:])
                if stage not in ("Closed Won", "Closed Lost"):
                    close = today + dt.timedelta(days=rng.randint(7, 45))  # rep pushed the date
            else:
                # future: earlier stage the further out it is
                days_out = (close - today).days
                pool = OPEN_STAGES[2:] if days_out < 45 else OPEN_STAGES[1:3] if days_out < 100 else OPEN_STAGES[:2]
                stage = wchoice(rng, pool)
            won = stage == "Closed Won"
            o = {
                "Demo_External_Id__c": f"DEMO-OPP-{n:04d}", "Account.Demo_External_Id__c": a["Demo_External_Id__c"],
                "Name": f"{a['Name']} - {product}{' Expansion' if expansion else ''}",
                "Type": "Existing Customer - Upgrade" if expansion else "New Customer",
                "StageName": stage, "CloseDate": close.isoformat(), "Amount": amt,
                "LeadSource": "" if expansion else wchoice(rng, LEAD_SOURCES),
                "NextStep": "" if stage.startswith("Closed") else rng.choice(
                    ["Schedule technical deep-dive", "Send revised pricing", "Security review in progress",
                     "Exec sponsor meeting", "Legal redlines", "Build business case with champion",
                     "Discovery call booked"]),
                "Description": rng.choice(LOSS_REASONS) if stage == "Closed Lost" else
                f"Primary competitor: {rng.choice(COMPETITORS)}",
                "Contract_Start_Date__c": close.isoformat() if won else "",
                "Contract_End_Date__c": (add_months(close, 12) - dt.timedelta(days=1)).isoformat() if won else "",
                "Prior_ARR__c": "", "Renewal_Status__c": "",
                "Data_Source__c": TAG, "_seg": a["Segment__c"],
            }
            opps.append(o)
            if won:
                is_customer = True
                a["Type"] = "Customer - Direct"

    # ---------- Renewals for every closed-won deal ----------
    r = 0
    for o in opps:
        if o["StageName"] != "Closed Won":
            continue
        r += 1
        start = dt.date.fromisoformat(o["Contract_Start_Date__c"])
        due = add_months(start, 12)
        prior = o["Amount"]
        base = {
            "Demo_External_Id__c": f"DEMO-REN-{r:04d}",
            "Account.Demo_External_Id__c": o["Account.Demo_External_Id__c"],
            "Name": o["Name"].replace(" Expansion", "") + f" - Renewal FY{due.year % 100:02d}",
            "Type": "Renewal", "Prior_ARR__c": prior, "LeadSource": "",
            "Original_Opportunity__r.Demo_External_Id__c": o["Demo_External_Id__c"],
            "Contract_Start_Date__c": due.isoformat(),
            "Contract_End_Date__c": (add_months(due, 12) - dt.timedelta(days=1)).isoformat(),
            "Data_Source__c": TAG, "_seg": o["_seg"],
        }
        x = rng.random()
        if due <= today - dt.timedelta(days=10):
            # renewal already decided
            if x < 0.68:
                amt, stage, status = round_amt(prior * rng.uniform(1.0, 1.10)), "Closed Won", "Renewed"
                desc = "Renewed with standard uplift"
            elif x < 0.86:
                amt, stage, status = round_amt(prior * rng.uniform(0.55, 0.85)), "Closed Won", "Renewed - Downsell"
                desc = rng.choice(["Seat reduction after layoffs", "Dropped add-on module", "Consolidated business units"])
            else:
                amt, stage, status = 0, "Closed Lost", "Churned"
                prior_amt = prior
                desc = rng.choice(["Churned to competitor", "Low adoption - did not renew", "Acquired; parent standardized elsewhere"])
            close = due + dt.timedelta(days=rng.randint(-20, 15))
            if stage == "Closed Lost":
                amt = prior_amt  # keep lost ARR visible on the opp
            nxt = ""
        else:
            # open renewal: filled in by plant_risk() once each account has a scenario
            base.update({"_open": True, "_due": due, "_prior": prior})
            renewals.append(base)
            continue
        base.update({"StageName": stage, "CloseDate": close.isoformat(), "Amount": amt,
                     "Renewal_Status__c": status, "Description": desc, "NextStep": nxt})
        renewals.append(base)

    cases, tasks, answer_key = plant_risk(random.Random(seed + 1), today, accounts, contacts, renewals)
    parents, event_tasks = plant_events(random.Random(seed + 3), today, accounts)
    tasks += event_tasks
    events_by_acc = {}
    for t in event_tasks:
        events_by_acc.setdefault(t["_acc"], []).append(f"{t['Event_Type__c']}@{t['ActivityDate']}")
    acc_of = {r["Demo_External_Id__c"]: r["Account.Demo_External_Id__c"] for r in renewals}
    for k in answer_key:
        k["events"] = ";".join(sorted(events_by_acc.get(acc_of[k["renewal_id"]], [])))
    roles = add_contact_roles(random.Random(seed + 2), accounts, contacts, opps, renewals)
    return accounts, parents, contacts, opps, renewals, roles, cases, tasks, answer_key


# ---------------------------------------------------------------------------
# Account Events: this plays the data provider (ZoomInfo, D&B, Clay...). In a real org the provider's
# integration writes the same thing: a Task with Type 'Account Event' and Event_Type__c on the account,
# and, for an acquisition, the acquirer as the Parent Account.
# ---------------------------------------------------------------------------
ACQUIRERS = ["Halvorsen Group", "Brightwater Holdings", "Corvane Industries", "Tallis Capital Partners",
             "Ostrander Global", "Kellerman Holdings"]
ACQUIRED_TARGETS = ["Pivotline Analytics", "Quillmark Data", "Ridgeway Software", "Sparrowhawk Labs"]
NEW_EXEC_TITLES = ["CFO", "CRO", "CIO"]
FUNDING_ROUNDS = ["Series B", "Series C", "Series D", "growth equity"]


def plant_events(rng, today, accounts):
    """Events per scenario, so each one tells a consistent story:
       acquired     Acquired 1-11 months ago (the acquirer becomes the Parent Account)
       downsell     Layoffs 1-5 months ago (most)
       delayed      New Executive 5-25 days ago (half). These accounts have gone quiet, so if alerts ever counted
                    as customer activity, GONE_QUIET would wrongly disappear and the answer-key test would fail
       strong       Funding or Made Acquisition (some): strengths, not risks
       healthy      decoy: the first healthy customer was acquired 14-30 months ago, outside the 12-month window"""
    parents, tasks = [], []
    used = iter(rng.sample(ACQUIRERS, len(ACQUIRERS)))

    def event(a, kind, months_ago, subject):
        when = today - dt.timedelta(days=int(months_ago * 30.4))
        slug = subject.lower().replace(" ", "-").replace(":", "").replace("%", "pct")
        tasks.append({"_acc": a["Demo_External_Id__c"], "Subject": subject, "Type": "Account Event",
                      "Event_Type__c": kind, "Status": "Completed", "Priority": "Normal",
                      "ActivityDate": when.isoformat(), "Data_Source__c": TAG,
                      "Description": f"Data provider alert (demo). Source: https://news.example.com/{a['_slug']}/{slug}"})

    def acquired(a, months_ago):
        name = next(used, None)
        if name is None:
            return
        pid = f"DEMO-PAR-{len(parents) + 1:03d}"
        parents.append({"Demo_External_Id__c": pid, "Name": name, "Type": "Other", "Data_Source__c": TAG,
                        "Website": f"https://www.{name.lower().replace(' ', '')}.example.com"})
        a["Parent.Demo_External_Id__c"] = pid
        event(a, "Acquired", months_ago, f"Acquired by {name}")

    decoy = next((a for a in accounts if a.get("_scenario") == "healthy"), None)
    for a in accounts:
        a.setdefault("Parent.Demo_External_Id__c", "")
        sc, x = a.get("_scenario"), rng.random()
        if sc == "acquired":
            acquired(a, rng.randint(1, 11))
        elif sc == "downsell" and x < 0.7:
            event(a, "Layoffs", rng.randint(1, 5), f"Announced layoffs: about {rng.choice([8, 10, 12, 15, 20])}% of staff")
        elif sc == "delayed" and x < 0.5:
            title = rng.choice(NEW_EXEC_TITLES)
            event(a, "New Executive", rng.randint(5, 25) / 30.4, f"New {title}: {rng.choice(FIRST)} {rng.choice(LAST)}")
        elif sc == "strong" and x < 0.4:
            event(a, "Funding", rng.randint(1, 11), f"Raised {rng.choice(FUNDING_ROUNDS)} funding")
        elif sc == "strong" and x < 0.7:
            event(a, "Made Acquisition", rng.randint(1, 11), f"Acquired {rng.choice(ACQUIRED_TARGETS)}")
        elif a is decoy:
            acquired(a, rng.randint(14, 30))  # decoy: an old acquisition that has settled
    return parents, tasks


def add_contact_roles(rng, accounts, contacts, opps, renewals):
    """Who was involved in each deal (OpportunityContactRole), so the champion is visible on the opportunity.

    New sale: the Champion (primary), the Economic Buyer and a Technical Buyer: the people who bought.
    Renewal:  the Champion (primary), the Economic Buyer and the customer's Admin. If the champion has left
              the company, the open renewal is down to the Admin alone: the champion only appears on the
              original deal, marked "Left company".
    """
    acc_by_id = {a["Demo_External_Id__c"]: a for a in accounts}
    cons = {}
    for c in contacts:
        cons.setdefault(c["Account.Demo_External_Id__c"], []).append(c)
    # every customer gets a day-to-day admin of our product (separate random stream: other data is unchanged)
    for a in accounts:
        if a["Type"] != "Customer - Direct":
            continue
        fn, ln = rng.choice(FIRST), rng.choice(LAST)
        admin = {"Demo_External_Id__c": f"DEMO-CON-{a['Demo_External_Id__c'][-3:]}-A",
                 "Account.Demo_External_Id__c": a["Demo_External_Id__c"], "FirstName": fn, "LastName": ln,
                 "Title": ADMIN_TITLE, "Email": f"{fn.lower()}.{ln.lower()}@{a['_slug']}.example.com",
                 "Phone": f"+1-555-{rng.randint(100,999)}-{rng.randint(1000,9999)}", "LeadSource": "",
                 "Data_Source__c": TAG, "_role": "Admin", "_is_champ": False, "Left_Company__c": "false"}
        contacts.append(admin)
        cons[a["Demo_External_Id__c"]].append(admin)

    def first(acc, role):
        return next((c for c in cons.get(acc, []) if c["_role"] == role and not c.get("_is_champ")), None)

    rows = []
    def add(opp, c, role, primary=False):
        if c:
            rows.append({"_opp": opp["Demo_External_Id__c"], "_con": c["Demo_External_Id__c"],
                         "Role": role, "IsPrimary": "true" if primary else "false"})

    for o in opps:  # new sales
        acc = o["Account.Demo_External_Id__c"]
        champ = next((c for c in cons.get(acc, []) if c.get("_is_champ")), None)
        add(o, champ, "Champion", primary=True)
        add(o, first(acc, "Economic Buyer"), "Economic Buyer")
        add(o, first(acc, "Technical Buyer"), "Technical Buyer")
    for r in renewals:
        acc = r["Account.Demo_External_Id__c"]
        champ = next((c for c in cons.get(acc, []) if c.get("_is_champ")), None)
        admin = first(acc, "Admin")
        champion_gone = champ is not None and champ.get("Left_Company__c") == "true"
        if r.get("_open") and (champion_gone or "ONE_CONTACT" in acc_by_id[acc].get("_acc_signals", ())):
            add(r, admin, "Admin", primary=True)  # the only person the rep is working with on the renewal
            continue
        add(r, champ, "Champion", primary=True)
        add(r, first(acc, "Economic Buyer"), "Economic Buyer")
        add(r, admin, "Admin", primary=champ is None)
    return rows


# ---------------------------------------------------------------------------
# Risk scenarios (see docs/risk-rubric.md)
#
# Each account with an open renewal gets one scenario. The scenario decides
# which warning signs we plant in Salesforce and what the rep's Renewal_Status__c says:
#
#   healthy      rep: On Track            no warning signs
#   strong       rep: On Track            no warning signs, plus clear strengths: high usage, a recent exec touch,
#                                         quote out early, champion engaged, expanding
#   downsell     rep: At Risk - Downsell  DOWNSELL + LOW_USAGE (+ maybe ESCALATIONS)
#   delayed      rep: At Risk - Delayed   SLIPPING + (CHAMPION_LEFT or BUYER_LEFT) + GONE_QUIET
#   hidden       rep: On Track            2-3 account warning signs the rep isn't reflecting
#   watch        rep: On Track            one or two moderate warning signs (lands in the Watch band)
#   false_alarm  rep: At Risk - Delayed   no warning signs (flag not backed by evidence)
#   acquired     rep: On Track            nothing wrong inside Salesforce, but the data provider reports the
#                                         customer was acquired in the last 12 months (see plant_events)
#
# The answer key records exactly which signals each open renewal carries, so the agent can be checked against it.
# ---------------------------------------------------------------------------
SIGNAL_POINTS = {"PAST_DUE": 30, "SLIPPING": 20, "DOWNSELL": 20, "LOW_USAGE": 20,
                 "CHAMPION_LEFT": 15, "BUYER_LEFT": 15, "ESCALATIONS": 15, "GONE_QUIET": 10, "STALLED": 10,
                 "USAGE_FALLING": 10, "ONE_CONTACT": 10}
SCENARIO_W = [("healthy", 30), ("strong", 12), ("acquired", 4), ("watch", 10), ("downsell", 12), ("delayed", 10), ("hidden", 13), ("false_alarm", 10)]
# Renewals due this quarter or next (or past due) cycle through every scenario, so both quarters show each case.
IN_SCOPE_CYCLE = ["delayed", "strong", "hidden", "acquired", "healthy", "downsell", "false_alarm", "watch", "hidden",
                  "strong"]
REP_STATUS = {"healthy": "On Track", "strong": "On Track", "acquired": "On Track", "hidden": "On Track", "watch": "On Track", "downsell": "At Risk - Downsell",
              "delayed": "At Risk - Delayed", "false_alarm": "At Risk - Delayed"}
ESCALATION_SUBJECTS = ["Sync failures blocking forecast roll-up", "SSO outage for sales team",
                       "Data export missing opportunities", "Dashboard performance degraded",
                       "Integration errors after CRM upgrade"]
ROUTINE_SUBJECTS = ["How to add a user", "Report filter question", "Request for training session",
                    "Change billing contact", "Feature request: custom fields"]
TASK_SUBJECTS = ["QBR", "Check-in call", "Sent product update", "Adoption review", "Exec sponsor sync",
                 "Renewal planning call", "Training session", "Roadmap preview", "Admin office hours",
                 "Success plan review", "Usage report sent"]
STRONG_TOUCHES = ["Exec sponsor sync", "QBR", "Success plan review", "Roadmap preview"]
# What the rep wrote on the renewal (Description, NextStep), varied by scenario
REP_NOTES = {
    "healthy": [("Standard renewal", "Renewal kickoff at 90 days"),
                ("Steady usage; no changes expected", "Confirm renewal contact"),
                ("Customer happy with support; renewing as is", "Send renewal quote")],
    "strong": [("Adding seats for a new sales team", "Send order form for expansion"),
               ("Champion asked to renew early and add Analytics Suite", "Countersign renewal with add-on"),
               ("Exec sponsor confirmed budget in QBR", "Collect signature"),
               ("Rolling out to EMEA team; asked for more licenses", "Send multi-year option")],
    "watch": [("Standard renewal", "Renewal kickoff at 90 days"),
              ("Usage review planned", "Schedule adoption review")],
    "hidden": [("Standard renewal", "Send renewal quote"), ("No concerns raised", "Renewal kickoff at 90 days"),
               ("Expect flat renewal", "Confirm renewal contact")],
    "downsell": [("Customer requested 30% seat reduction", "Exec QBR to defend seat count"),
                 ("Budget cuts; asking for fewer seats", "Propose right-sized package"),
                 ("Evaluating cheaper competitor for part of the footprint", "Exec QBR to defend seat count")],
    "delayed": [("Procurement slow; renewal paperwork not started", "Secure short-term extension"),
                ("New CFO reviewing all vendor contracts", "Secure short-term extension"),
                ("Legal reviewing new data terms", "Get redlines back from customer legal")],
    "acquired": [("No concerns raised", "Send renewal quote"), ("Customer says nothing changes for now", "Renewal kickoff at 90 days")],
    "false_alarm": [("Rep worried about timing; customer has not confirmed", "Confirm signature date"),
                    ("Customer slow to reply to renewal email", "Confirm signature date")],
}


def quarter_bounds(d):
    """Calendar quarter (the demo org's fiscal year starts in January)."""
    start = dt.date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    return start, add_months(start, 3) - dt.timedelta(days=1)


def plant_risk(rng, today, accounts, contacts, renewals):
    q_start, q_end = quarter_bounds(today)
    nq_start, nq_end = quarter_bounds(q_end + dt.timedelta(days=1))
    acc_by_id = {a["Demo_External_Id__c"]: a for a in accounts}
    open_by_acc = {}
    for r in renewals:
        if r.get("_open"):
            open_by_acc.setdefault(r["Account.Demo_External_Id__c"], []).append(r)

    # 1. Pick a scenario per account (accounts renewing by the end of next quarter cycle through every scenario)
    def in_scope(r):
        return r["_due"] <= nq_end
    accs = sorted(open_by_acc, key=lambda a: min(r["_due"] for r in open_by_acc[a]))
    i = 0
    for acc_id in accs:
        if any(in_scope(r) for r in open_by_acc[acc_id]):
            acc_by_id[acc_id]["_scenario"] = IN_SCOPE_CYCLE[i % len(IN_SCOPE_CYCLE)]
            acc_by_id[acc_id]["_in_scope"] = True
            i += 1
        else:
            acc_by_id[acc_id]["_scenario"] = wchoice(rng, SCENARIO_W)

    # 2. Decide the account-level signals for each scenario. Accounts renewing this quarter or next take the
    #    variants in turn, so the demo shows each one; the rest pick at random.
    turn = {}
    has_buyer = {c["Account.Demo_External_Id__c"] for c in contacts if c["_role"] == "Economic Buyer"}
    def variant(sc, options):
        if a["Demo_External_Id__c"] not in has_buyer:  # can't lose an economic buyer the account never had
            options = [o for o in options if "BUYER_LEFT" not in o]
        pick = rng.choice(options)
        if not a.get("_in_scope"):
            return pick
        turn[sc] = turn.get(sc, -1) + 1
        return options[turn[sc] % len(options)]
    for a in accounts:
        sc = a.get("_scenario")
        sig = set()
        if sc == "downsell":
            sig = {"LOW_USAGE"} | ({"ESCALATIONS"} if rng.random() < 0.5 else set())
        elif sc == "delayed":  # the person driving the renewal left: the champion, or the economic buyer
            sig = variant(sc, [{"BUYER_LEFT", "GONE_QUIET"}, {"CHAMPION_LEFT", "GONE_QUIET"}])
        elif sc == "hidden":
            sig = variant(sc, [{"ESCALATIONS", "LOW_USAGE", "GONE_QUIET"}, {"BUYER_LEFT", "ESCALATIONS", "LOW_USAGE"},
                               {"CHAMPION_LEFT", "ESCALATIONS", "GONE_QUIET"}])
        elif sc == "watch":
            sig = variant(sc, [{"ONE_CONTACT", "GONE_QUIET"}, {"LOW_USAGE"}, {"ESCALATIONS", "GONE_QUIET"},
                               {"CHAMPION_LEFT"}, {"BUYER_LEFT", "GONE_QUIET"}])
        a["_acc_signals"] = sig

    # 3. Fill in the open renewals (rep status, amount, close date, stage) per scenario
    for acc_id, rens in open_by_acc.items():
        sc = acc_by_id[acc_id]["_scenario"]
        for r in rens:
            due, prior = r["_due"], r["_prior"]
            days_out = (due - today).days
            desc, nxt = rng.choice(REP_NOTES[sc])
            if sc == "downsell":
                amt = round_amt(prior * rng.uniform(0.5, 0.8))
            elif sc == "strong":
                amt = round_amt(prior * rng.uniform(1.10, 1.30))  # expanding
            else:
                amt = round_amt(prior * rng.uniform(1.0, 1.04))  # flat to a small uplift
            if sc == "delayed":
                close = due + dt.timedelta(days=rng.randint(30, 90))   # rep pushed it past the renewal date
            elif due >= today:
                close = due
            else:
                close = today + dt.timedelta(days=rng.randint(3, 10))  # past due: rep moved close date forward
            stage = ("Negotiation" if days_out < 30 else "Renewal Quote" if days_out < 90
                     else "Value Review" if days_out < 180 else "Renewal Planning")
            if sc in ("downsell", "delayed") and stage == "Negotiation":
                stage = "Value Review"  # pushed back while terms are reworked
            if sc == "hidden" and 0 <= days_out <= 60 and rng.random() < 0.5:
                stage = "Value Review"  # quietly stuck
            if sc == "strong" and stage in EARLY_RENEWAL_STAGES:
                stage = "Renewal Quote"  # quote out early
            r.update({"StageName": stage, "CloseDate": close.isoformat(), "Amount": amt,
                      "Renewal_Status__c": REP_STATUS[sc], "Description": desc, "NextStep": nxt})

    # 4. Write account-level signals into Salesforce records
    cases, tasks = [], []
    con_by_acc = {}
    for c in contacts:
        con_by_acc.setdefault(c["Account.Demo_External_Id__c"], []).append(c)
    n_case = 0
    for a in accounts:
        acc_id, sig = a["Demo_External_Id__c"], a["_acc_signals"]
        is_customer = a["Type"] == "Customer - Direct"
        # License utilization over the last 30, 90 and 180 days (customers only). Only 30 days is scored;
        # the longer windows give each account a believable trend.
        set_usage(rng, a, sig, is_customer)
        # Champion: the contact whose title maps to the Champion role (else the first contact)
        cons = con_by_acc.get(acc_id, [])
        champ = next((c for c in cons if c["_role"] == "Champion"), cons[0] if cons else None)
        # the Economic Buyer named on deals (same pick as add_contact_roles)
        buyer = next((c for c in cons if c["_role"] == "Economic Buyer" and c is not champ), None)
        if buyer is None:
            sig.discard("BUYER_LEFT")  # no economic buyer to lose
        for c in cons:
            c["_is_champ"] = c is champ
            # noise: someone else occasionally leaves (must NOT trigger CHAMPION_LEFT or BUYER_LEFT)
            c["Left_Company__c"] = "true" if (c is champ and "CHAMPION_LEFT" in sig) or (
                c is buyer and "BUYER_LEFT" in sig) or (
                c is not champ and c is not buyer and rng.random() < 0.06) else "false"
        if not is_customer:
            continue
        # Cases: history for everyone (closed, any priority) + routine open low/medium noise
        for _ in range(rng.randint(1, 4)):
            n_case += 1
            cases.append(case_row(n_case, acc_id, rng.choice(ROUTINE_SUBJECTS + ESCALATION_SUBJECTS),
                                  rng.choice(["High", "Medium", "Low"]), "Closed"))
        if rng.random() < 0.4:
            n_case += 1
            cases.append(case_row(n_case, acc_id, rng.choice(ROUTINE_SUBJECTS), rng.choice(["Medium", "Low"]),
                                  rng.choice(["New", "Working"])))
        if "ESCALATIONS" in sig:
            for _ in range(rng.randint(1, 2)):
                n_case += 1
                cases.append(case_row(n_case, acc_id, rng.choice(ESCALATION_SUBJECTS), "High",
                                      rng.choice(["New", "Working", "Escalated"])))
        # Activity: completed touches; newest within 25 days (strong: an exec touch within 7), or 35-120 if GONE_QUIET
        strong = a.get("_scenario") == "strong"
        newest = rng.randint(35, 120) if "GONE_QUIET" in sig else rng.randint(1, 7) if strong else rng.randint(2, 25)
        a["_newest_touch"] = newest
        for k in range(rng.randint(3, 7)):
            ago = newest if k == 0 else rng.randint(newest + 3, 180)
            subject = rng.choice(STRONG_TOUCHES if strong and k == 0 else TASK_SUBJECTS)
            tasks.append({"_acc": acc_id, "Subject": subject, "Status": "Completed",
                          "Priority": "Normal", "ActivityDate": (today - dt.timedelta(days=ago)).isoformat(),
                          "Data_Source__c": TAG})
        if rng.random() < 0.5:  # noise: a scheduled (not completed) future task doesn't count as activity
            tasks.append({"_acc": acc_id, "Subject": "Renewal planning call", "Status": "Not Started",
                          "Priority": "Normal", "ActivityDate": (today + dt.timedelta(days=rng.randint(3, 20))).isoformat(),
                          "Data_Source__c": TAG})

    # 5. Answer key: what each open renewal really looks like
    key = []
    for acc_id, rens in open_by_acc.items():
        a = acc_by_id[acc_id]
        for r in rens:
            due, close = r["_due"], dt.date.fromisoformat(r["CloseDate"])
            sig = set(a["_acc_signals"])
            if due < today:
                sig.add("PAST_DUE")
            elif close > due:  # only counts before the renewal date; afterwards PAST_DUE covers it
                sig.add("SLIPPING")
            if r["Amount"] <= 0.9 * r["_prior"]:
                sig.add("DOWNSELL")
            if (due - today).days <= 60 and r["StageName"] in EARLY_RENEWAL_STAGES:
                sig.add("STALLED")
            u30, u180 = a.get("License_Utilization_30d__c"), a.get("License_Utilization_180d__c")
            if u30 not in ("", None) and u180 not in ("", None) and u30 <= u180 - 15:
                sig.add("USAGE_FALLING")  # follows from the usage trend, planted or not
            score = sum(SIGNAL_POINTS[s] for s in sig)
            # Strengths (docs/risk-rubric.md): positive evidence, never scored
            util = a.get("License_Utilization_30d__c")
            champ = next((c for c in con_by_acc.get(acc_id, []) if c.get("_is_champ")), None)
            strengths = {name for name, yes in [
                ("HIGH_USAGE", util != "" and util is not None and util >= 80),
                ("RECENT_TOUCH", a.get("_newest_touch") is not None and a["_newest_touch"] <= 14),
                ("CHAMPION_ENGAGED", champ is not None and champ["Left_Company__c"] == "false"
                 and "ONE_CONTACT" not in sig),
                ("QUOTE_OUT", r["StageName"] in ("Renewal Quote", "Negotiation")),
                ("EXPANDING", r["Amount"] >= 1.05 * r["_prior"]),
            ] if yes}
            key.append({
                "renewal_id": r["Demo_External_Id__c"], "account": a["Name"], "segment": a["Segment__c"],
                "rep": a["Demo_Rep__c"],
                "renewal_date": due.isoformat(), "in_scope_this_quarter": "yes" if due <= q_end else "no",
                "in_scope_next_quarter": "yes" if nq_start <= due <= nq_end else "no",
                "scenario": a["_scenario"], "rep_status": r["Renewal_Status__c"],
                "prior_arr": r["_prior"], "amount": r["Amount"],
                "signals": ";".join(sorted(sig, key=lambda s: -SIGNAL_POINTS[s])), "score": score,
                "band": "At Risk" if score >= 40 else "Watch" if score >= 20 else "Healthy",
                "strengths": ";".join(sorted(strengths)),
            })
    key.sort(key=lambda k: (k["renewal_date"], k["renewal_id"]))
    # On Track examples per quarter: no warning signs, rep agrees, 3+ strengths; top 2 by prior ARR
    for col in ("in_scope_this_quarter", "in_scope_next_quarter"):
        ok = [k for k in key if k[col] == "yes" and k["score"] == 0 and k["rep_status"] == "On Track"
              and len(k["strengths"].split(";")) >= 3 and k["strengths"]]
        picks = {k["renewal_id"] for k in sorted(ok, key=lambda k: (-k["prior_arr"], k["renewal_date"]))[:2]}
        for k in key:
            k[col.replace("in_scope", "on_track_pick")] = "yes" if k["renewal_id"] in picks else "no"
    return cases, tasks, key


def set_usage(rng, a, sig, is_customer):
    """30-day usage decides the score. The trend behind it varies:
       LOW_USAGE  falling from healthy levels (most), or low all along
       strong     high and rising
       others     steady, plus a dip that's still 50%+ now (USAGE_FALLING but not LOW_USAGE), and a decoy:
                  a recovery from a low 180-day average (neither fires)"""
    clamp = lambda x: max(5, min(99, x))
    if not is_customer:
        u30 = u90 = u180 = ""
    elif "LOW_USAGE" in sig:
        u30 = rng.randint(22, 44)
        if rng.random() < 0.7:  # falling
            u90 = clamp(u30 + rng.randint(10, 20))
            u180 = clamp(u90 + rng.randint(8, 18))
        else:                   # low all along
            u90, u180 = clamp(u30 + rng.randint(-4, 5)), clamp(u30 + rng.randint(-4, 6))
    elif a.get("_scenario") == "strong":
        u30 = rng.randint(85, 98)
        u90 = clamp(u30 - rng.randint(2, 8))
        u180 = clamp(u90 - rng.randint(3, 10))
    else:
        x = rng.random()
        if x < 0.15:    # dipping: still 50%+ over 30 days (no LOW_USAGE), but USAGE_FALLING fires
            u30 = rng.randint(52, 62)
            u90, u180 = clamp(u30 + rng.randint(8, 14)), clamp(u30 + rng.randint(16, 26))
        elif x < 0.25:  # decoy: recovered after a slow rollout; the low 180-day average doesn't count
            u30 = rng.randint(62, 80)
            u90, u180 = clamp(u30 - rng.randint(8, 15)), rng.randint(30, 45)
        else:           # steady
            u30 = rng.randint(55, 96)
            u90, u180 = clamp(u30 + rng.randint(-5, 5)), clamp(u30 + rng.randint(-8, 8))
    a["License_Utilization_30d__c"], a["License_Utilization_90d__c"], a["License_Utilization_180d__c"] = u30, u90, u180


def case_row(n, acc_id, subject, priority, status):
    return {"Account.Demo_External_Id__c": acc_id, "Subject": subject, "Priority": priority, "Status": status,
            "Origin": "Email", "Data_Source__c": TAG}


def write_csv(path, rows):
    cols = list(dict.fromkeys(k for r in rows for k in r if not k.startswith("_")))  # every column any row uses
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def sf(*args):
    print("+ sf " + " ".join(args), flush=True)
    res = subprocess.run(["sf", *args], text=True, capture_output=True)
    print(res.stdout[-2500:], res.stderr[-2500:], sep="\n", flush=True)
    if res.returncode != 0:
        sys.exit(f"sf command failed ({res.returncode})")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--target-org", default="revops-demo")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--as-of", default=dt.date.today().isoformat(), help="'today' for date math (YYYY-MM-DD)")
    p.add_argument("--no-load", action="store_true", help="write CSVs only")
    p.add_argument("--no-wipe", action="store_true", help="don't delete existing tagged records first")
    args = p.parse_args()

    today = dt.date.fromisoformat(args.as_of)
    accounts, parents, contacts, opps, renewals, roles, cases, tasks, answer_key = build(args.seed, today)
    if not args.no_load:  # each opportunity gets its record type (New Sale or Renewal)
        rt = record_type_ids(args.target_org)
        for o in opps:
            o["RecordTypeId"] = rt["New_Sale"]
        for r in renewals:
            r["RecordTypeId"] = rt["Renewal"]
    os.makedirs(OUT, exist_ok=True)
    files = {
        "Parent": write_csv(os.path.join(OUT, "parent_accounts.csv"), parents),  # acquirers, loaded first
        "Account": write_csv(os.path.join(OUT, "accounts.csv"), accounts),
        "Contact": write_csv(os.path.join(OUT, "contacts.csv"), contacts),
        "Opportunity": write_csv(os.path.join(OUT, "opportunities.csv"), opps),
        "Renewal": write_csv(os.path.join(OUT, "renewals.csv"), renewals),
        "Case": write_csv(os.path.join(OUT, "cases.csv"), cases),
    }
    write_csv(os.path.join(OUT, "answer_key.csv"), answer_key)
    print(f"Generated {len(accounts)} accounts, {len(contacts)} contacts, {len(opps)} opportunities, "
          f"{len(renewals)} renewals, {len(roles)} contact roles, {len(cases)} cases, {len(tasks)} tasks -> {OUT}")
    print(f"Answer key: {OUT}/answer_key.csv (as of {today}, {len(answer_key)} open renewals)")
    if args.no_load:
        return

    if not args.no_wipe:
        subprocess.run([sys.executable, os.path.join(HERE, "wipe.py"), "--target-org", args.target_org, "--yes"], check=True)
    org = ["--target-org", args.target_org, "--wait", "15", "--external-id", "Demo_External_Id__c"]
    sf("data", "upsert", "bulk", "--sobject", "Account", "--file", files["Parent"], *org)
    sf("data", "upsert", "bulk", "--sobject", "Account", "--file", files["Account"], *org)
    sf("data", "upsert", "bulk", "--sobject", "Contact", "--file", files["Contact"], *org)
    sf("data", "upsert", "bulk", "--sobject", "Opportunity", "--file", files["Opportunity"], *org)
    sf("data", "upsert", "bulk", "--sobject", "Opportunity", "--file", files["Renewal"], *org)
    ins = ["--target-org", args.target_org, "--wait", "15"]
    sf("data", "import", "bulk", "--sobject", "Case", "--file", files["Case"], *ins)
    # Tasks link to accounts by Salesforce Id (WhatId is polymorphic), so look the Ids up first
    acc_ids = account_id_map(args.target_org)
    for t in tasks:
        t["WhatId"] = acc_ids[t["_acc"]]
    sf("data", "import", "bulk", "--sobject", "Task", "--file", write_csv(os.path.join(OUT, "tasks.csv"), tasks), *ins)
    # Contact roles link by Salesforce Id too (deleted automatically with their opportunity by wipe.py)
    opp_ids, con_ids = demo_id_map(args.target_org, "Opportunity"), demo_id_map(args.target_org, "Contact")
    for r in roles:
        r["OpportunityId"], r["ContactId"] = opp_ids[r["_opp"]], con_ids[r["_con"]]
    sf("data", "import", "bulk", "--sobject", "OpportunityContactRole", "--file",
       write_csv(os.path.join(OUT, "contact_roles.csv"), roles), *ins)
    # Record which "today" the org's data was built around; tests and evals read this
    with open(LOADED_AS_OF_FILE, "w") as f:
        f.write(f"{today.isoformat()}\n{args.seed}\n")
    print(f"Load complete (data built as of {today}).")


def record_type_ids(org):
    res = subprocess.run(["sf", "data", "query", "--query", "SELECT Id, DeveloperName FROM RecordType "
                          "WHERE SobjectType = 'Opportunity' AND DeveloperName IN ('New_Sale', 'Renewal')",
                          "--target-org", org, "--json"], text=True, capture_output=True)
    ids = {r["DeveloperName"]: r["Id"] for r in json.loads(res.stdout)["result"]["records"]}
    if set(ids) != {"New_Sale", "Renewal"}:
        sys.exit("Record types New_Sale and Renewal not found: deploy force-app first.")
    return ids


def demo_id_map(org, sobject):
    res = subprocess.run(["sf", "data", "query", "--query",
                          f"SELECT Id, Demo_External_Id__c FROM {sobject} WHERE Data_Source__c = 'Demo Data'",
                          "--target-org", org, "--json"], text=True, capture_output=True)
    return {r["Demo_External_Id__c"]: r["Id"] for r in json.loads(res.stdout)["result"]["records"]}


def account_id_map(org):
    res = subprocess.run(["sf", "data", "query", "--query",
                          "SELECT Id, Demo_External_Id__c FROM Account WHERE Data_Source__c = 'Demo Data'",
                          "--target-org", org, "--json"], text=True, capture_output=True)
    return {r["Demo_External_Id__c"]: r["Id"] for r in json.loads(res.stdout)["result"]["records"]}


if __name__ == "__main__":
    main()
