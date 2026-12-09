#!/usr/bin/env python3
"""Simulate an overnight change on a demo account, to show the brief noticing it on its own.

  python3 scripts/demo-data/simulate_change.py            # a Watch account's champion leaves + an escalation is opened
  python3 scripts/demo-data/simulate_change.py --account "Evergale Networks"
  python3 scripts/demo-data/simulate_change.py --undo     # put everything back

Only touches records tagged Data_Source__c = 'Demo Data'. Remembers what it changed in out/simulated_change.json.
"""
import argparse
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "out", "simulated_change.json")
CASE_SUBJECT = "[Simulated] Executive escalation: considering alternatives at renewal"


def sf(*args):
    res = subprocess.run(["sf", *args, "--json"], capture_output=True, text=True)
    data = json.loads(res.stdout)
    if data.get("status") != 0:
        sys.exit(f"sf {' '.join(args[:3])} failed: {data.get('message')}")
    return data["result"]


def q(soql, org):
    return sf("data", "query", "--query", soql, "--target-org", org)["records"]


def esc(s):
    return s.replace("\\", "\\\\").replace("'", "\\'")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help="demo account name (default: the first Watch renewal in the answer key)")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--target-org", default="revops-demo")
    args = ap.parse_args()
    org = args.target_org

    if args.undo:
        if not os.path.exists(STATE):
            sys.exit("Nothing to undo.")
        st = json.load(open(STATE))
        sf("data", "update", "record", "--sobject", "Contact", "--record-id", st["contact_id"],
           "--values", "Left_Company__c=false", "--target-org", org)
        sf("data", "delete", "record", "--sobject", "Case", "--record-id", st["case_id"], "--target-org", org)
        os.remove(STATE)
        print(f"Undone: {st['contact_name']} is back at {st['account']}, simulated case deleted.")
        return

    if os.path.exists(STATE):
        sys.exit("A simulated change is already applied. Run with --undo first.")
    name = args.account
    if not name:
        key = list(csv.DictReader(open(os.path.join(HERE, "out", "answer_key.csv"))))
        name = next(k["account"] for k in key if k["band"] == "Watch")
    acc = q(f"SELECT Id, Name FROM Account WHERE Name = '{esc(name)}' AND Data_Source__c = 'Demo Data'", org)
    if not acc:
        sys.exit(f"No demo account named {name!r}")
    acc_id = acc[0]["Id"]
    # the Champion contact role on the account's open renewal
    champ = q(f"SELECT ContactId, Contact.Name, Contact.Title FROM OpportunityContactRole WHERE Role = 'Champion' "
              f"AND Opportunity.AccountId = '{acc_id}' AND Opportunity.Type = 'Renewal' AND Opportunity.IsClosed = false "
              "AND Contact.Left_Company__c = false LIMIT 1", org)
    if not champ:
        sys.exit(f"{name} has no active champion on an open renewal to simulate leaving.")
    c = {"Id": champ[0]["ContactId"], **champ[0]["Contact"]}
    sf("data", "update", "record", "--sobject", "Contact", "--record-id", c["Id"],
       "--values", "Left_Company__c=true", "--target-org", org)
    case = sf("data", "create", "record", "--sobject", "Case", "--target-org", org, "--values",
              f"AccountId={acc_id} Subject='{CASE_SUBJECT}' Priority=High Status=Escalated Origin=Email "
              "Data_Source__c='Demo Data'")
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump({"account": name, "contact_id": c["Id"], "contact_name": c["Name"], "case_id": case["id"]},
              open(STATE, "w"), indent=2)
    print(f"Simulated overnight change at {name}: champion {c['Name']} ({c['Title']}) left, "
          f"and a High-priority escalation was opened. Undo with --undo.")


if __name__ == "__main__":
    main()
