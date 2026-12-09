"""Checks the live org against the demo-data answer key.

Needs the demo data loaded with:  python3 scripts/demo-data/generate.py
The loader records the date and seed it used (scripts/demo-data/out/loaded_as_of.txt). The answer key is
regenerated here for that same date and seed (deterministic, nothing is loaded), so it always matches the org.
"""
import csv
import datetime as dt
import os
import subprocess
import sys

import pytest

import risk
from salesforce import Salesforce

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
LOADED = os.path.join(ROOT, "scripts/demo-data/out/loaded_as_of.txt")
if not os.path.exists(LOADED):
    pytest.skip("demo data load date unknown: run scripts/demo-data/generate.py first", allow_module_level=True)
with open(LOADED) as _f:
    _date, _seed = _f.read().split()[:2]
AS_OF, SEED = dt.date.fromisoformat(_date), _seed


@pytest.fixture(scope="module")
def key():
    # The generator runs on the system Python (3.9+) and needs no extra packages
    subprocess.run(["python3", os.path.join(ROOT, "scripts/demo-data/generate.py"), "--no-load",
                    "--as-of", AS_OF.isoformat(), "--seed", SEED], check=True, capture_output=True)
    with open(os.path.join(ROOT, "scripts/demo-data/out/answer_key.csv")) as f:
        return {r["renewal_id"]: r for r in csv.DictReader(f)}


@pytest.fixture(scope="module")
def sf():
    return Salesforce(os.environ.get("REVOPS_ORG", "revops-demo"))


@pytest.fixture(scope="module")
def all_open(sf):
    return {r["demo_id"]: r for r in risk.assess_renewals(sf, "all_open", AS_OF)["renewals"]}


def test_same_renewals(key, all_open):
    assert set(all_open) == set(key)


def test_signals_scores_and_bands_match(key, all_open):
    wrong = []
    for rid, k in key.items():
        got = all_open[rid]
        got_codes = {s["code"] for s in got["signals"]}
        want_codes = set(filter(None, k["signals"].split(";")))
        if got_codes != want_codes or got["score"] != int(k["score"]) or got["band"] != k["band"]:
            wrong.append((rid, k["account"], sorted(want_codes), sorted(got_codes)))
    assert not wrong, wrong


def test_this_quarter_scope_and_arr(sf, key):
    res = risk.assess_renewals(sf, "this_quarter", AS_OF)
    want = {rid for rid, k in key.items() if k["in_scope_this_quarter"] == "yes"}
    assert {r["demo_id"] for r in res["renewals"]} == want
    want_at_risk_arr = sum(float(key[r]["prior_arr"]) for r in want if key[r]["band"] == "At Risk")
    assert res["summary"]["at_risk"]["prior_arr"] == pytest.approx(want_at_risk_arr)


def test_rep_vs_evidence_flags(sf, key):
    res = risk.assess_renewals(sf, "all_open", AS_OF)
    for r in res["renewals"]:
        scenario = key[r["demo_id"]]["scenario"]
        if scenario == "hidden":
            assert r["rep_vs_evidence"] and r["rep_vs_evidence"].startswith("hidden_risk"), r["account"]
        if scenario == "false_alarm" and r["band"] == "Healthy":
            assert r["rep_vs_evidence"] and r["rep_vs_evidence"].startswith("unsupported_flag"), r["account"]


def test_detail_lookup_by_account_name(sf, key):
    # pick an At Risk renewal whose account has no other open renewal, then look it up by account name
    per_account = {}
    for k in key.values():
        per_account.setdefault(k["account"], []).append(k)
    pick = next(rows[0] for rows in per_account.values() if len(rows) == 1 and rows[0]["band"] == "At Risk")
    d = risk.renewal_detail(sf, pick["account"], AS_OF)
    assert d.get("demo_id") == pick["renewal_id"] and d["band"] == "At Risk", d
    assert {s["code"] for s in d["signals"]} == set(pick["signals"].split(";"))


def test_hidden_risk_and_unsupported_flag_totals(sf, key):
    res = risk.assess_renewals(sf, "all_open", AS_OF)["summary"]
    hidden = [k for k in key.values() if not k["rep_status"].startswith("At Risk") and k["band"] == "At Risk"]
    unsupported = [k for k in key.values() if k["rep_status"].startswith("At Risk") and k["band"] == "Healthy"]
    assert res["hidden_risk"]["count"] == len(hidden)
    assert res["hidden_risk"]["prior_arr"] == pytest.approx(sum(float(k["prior_arr"]) for k in hidden))
    assert res["unsupported_flags"]["count"] == len(unsupported)
    assert res["unsupported_flags"]["prior_arr"] == pytest.approx(sum(float(k["prior_arr"]) for k in unsupported))


def test_strengths_match(key, all_open):
    wrong = []
    for rid, k in key.items():
        got = {s["code"] for s in all_open[rid]["strengths"]}
        want = set(filter(None, k["strengths"].split(";")))
        if got != want:
            wrong.append((rid, k["account"], sorted(want), sorted(got)))
    assert not wrong, wrong


@pytest.mark.parametrize("period", ["this_quarter", "next_quarter"])
def test_on_track_picks_match(sf, key, period):
    res = risk.assess_renewals(sf, period, AS_OF)
    want = {k["account"] for k in key.values() if k[f"on_track_pick_{period}"] == "yes"}
    assert {p["account"] for p in res["on_track"]} == want
    assert want, "the demo data should show at least one On Track example each quarter"


def test_account_events_match_the_key(sf, key):
    """The data provider alerts in the org are exactly the ones the generator planted."""
    got = {}
    for t in sf.query("SELECT Account.Name, Event_Type__c, ActivityDate FROM Task WHERE Type = 'Account Event' "
                      "AND Data_Source__c = 'Demo Data'"):
        got.setdefault(t["Account"]["Name"], set()).add(f"{t['Event_Type__c']}@{t['ActivityDate']}")
    want = {}
    for k in key.values():
        if k["events"]:
            want.setdefault(k["account"], set()).update(k["events"].split(";"))
    assert {a: e for a, e in got.items() if a in want} == want


def test_acquired_accounts_have_the_acquirer_as_parent(sf):
    for t in sf.query("SELECT Account.Parent.Name, Subject FROM Task WHERE Type = 'Account Event' "
                      "AND Event_Type__c = 'Acquired' AND Data_Source__c = 'Demo Data'"):
        assert t["Subject"] == f"Acquired by {t['Account']['Parent']['Name']}"
