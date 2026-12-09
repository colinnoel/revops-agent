"""The grader must pass a correct answer and catch each kind of mistake. No Salesforce needed."""
from grader import grade

U = "https://example.my.salesforce.com/"
TRUTH = {
    "records": [
        {"account": "Orchard Systems", "band": "At Risk", "disagreement": True, "prior_arr": 589500,
         "amount": 629500, "salesforce_id": "006AAAAAAAAAAAAAA1"},
        {"account": "Zephyr Retail Co", "band": "At Risk", "disagreement": False, "prior_arr": 116000,
         "amount": 123000, "salesforce_id": "006AAAAAAAAAAAAAA2"},
        {"account": "Evergale Networks", "band": "Watch", "disagreement": False, "prior_arr": 54000,
         "amount": 57500, "salesforce_id": "006AAAAAAAAAAAAAA3"},
        {"account": "Moonridge Labs", "band": "Healthy", "disagreement": True, "prior_arr": 267500,
         "amount": 288000, "salesforce_id": "006AAAAAAAAAAAAAA4"},
        {"account": "Northpass Consulting", "band": "Healthy", "disagreement": False, "prior_arr": 50500,
         "amount": 53000, "salesforce_id": "006AAAAAAAAAAAAAA5"},
    ],
    "at_risk_total": 705500,
    "all_accounts": ["Orchard Systems", "Zephyr Retail Co", "Evergale Networks", "Moonridge Labs",
                     "Northpass Consulting", "Summit Ash Outfitters"],
    "known_money": {589500, 629500, 116000, 123000, 54000, 57500, 267500, 288000, 50500, 53000, 705500},
    "known_percents": {41, 38},
    "known_cases": {"00001089"},
    "known_opp_ids": {f"006AAAAAAAAAAAAAA{i}" for i in range(1, 6)},
}

GOOD = f"""## $705.5K at risk this quarter (2 of 5 renewals)

| | Account | ARR | Renews | Rep says |
|---|---|---|---|---|
| 🔴 | Orchard Systems | $589.5K | Dec 15 | On Track ⚠️ |
| 🔴 | Zephyr Retail Co | $116K | Dec 4 (past due) | At Risk |
| 🟡 | Evergale Networks | $54K | Feb 17 | On Track |
| 🟢 | Moonridge Labs | $267.5K | Jan 20 | At Risk ⚠️ |
| 🟢 | Northpass Consulting | $50.5K | Dec 22 | On Track |

⚠️ = rep status and evidence disagree

---

### 🔴 Orchard Systems: $589.5K
**Why:** 41% license use · open case #00001089
**Do:** Book an exec call.

### 🔴 Zephyr Retail Co: $116K
**Why:** past due · champion left
**Do:** Find a new sponsor.

### 🟡 Evergale Networks: $54K
**Why:** low usage (under 50%)
**Do:** Run an adoption review.

### 🟢 Moonridge Labs: flag not backed by evidence
**Why:** no warning signs fired
**Do:** Ask the rep.

---

**Links** (Cmd+double-click):
- Orchard: {U}006AAAAAAAAAAAAAA1
- Zephyr: {U}006AAAAAAAAAAAAAA2
- Evergale: {U}006AAAAAAAAAAAAAA3
- Moonridge: {U}006AAAAAAAAAAAAAA4
"""


def failed(answer):
    return {c.name for c in grade(answer, TRUTH) if not c.passed}


def test_good_answer_passes_everything():
    assert failed(GOOD) == set()


def test_wrong_total():
    assert "headline $ at risk" in failed(GOOD.replace("$705.5K at risk", "$1.2M at risk"))


def test_wrong_count():
    assert failed(GOOD.replace("(2 of 5", "(3 of 5")) == {"headline count"}


def test_missing_deal():
    bad = GOOD.replace("| 🔴 | Zephyr Retail Co | $116K | Dec 4 (past due) | At Risk |\n", "")
    assert "table lists every renewal with the right risk level" in failed(bad)


def test_wrong_color():
    bad = GOOD.replace("| 🟡 | Evergale", "| 🟢 | Evergale")
    assert "table lists every renewal with the right risk level" in failed(bad)


def test_made_up_account():
    bad = GOOD.replace("| 🟢 | Northpass Consulting |", "| 🟢 | Acme Corp |")
    assert "no made-up accounts in the table" in failed(bad)


def test_missed_disagreement():
    assert "every rep-vs-evidence disagreement flagged ⚠️" in failed(GOOD.replace("| On Track ⚠️ |", "| On Track |"))


def test_missing_block():
    bad = GOOD.replace("### 🟡 Evergale Networks: $54K\n**Why:** low usage (under 50%)\n**Do:** Run an adoption review.\n", "")
    assert "Why/Do block for each risky, ⚠️ or On Track pick" in failed(bad)


def test_fake_numbers_case_and_percent():
    assert "every $ figure is real" in failed(GOOD.replace("Book an exec call.", "Saves $250K."))
    assert "every % is real" in failed(GOOD.replace("41% license", "12% license"))
    assert "every case number is real" in failed(GOOD.replace("#00001089", "#00009999"))


def test_missing_or_fake_link():
    assert "links for every renewal that needs action" in failed(GOOD.replace(f"- Zephyr: {U}006AAAAAAAAAAAAAA2\n", ""))
    assert "links for every renewal that needs action" in failed(GOOD.replace("006AAAAAAAAAAAAAA3", "006ZZZZZZZZZZZZZZ9"))


def test_why_do_labels():
    assert failed(GOOD.replace("**Why:** no warning signs fired", "**Why the score is 0:** no warning signs fired")) == set()
    assert "Why/Do block for each risky, ⚠️ or On Track pick" in failed(GOOD.replace("**Do:** Ask the rep.", "Ask the rep."))


def _with_pick():
    truth = {**TRUTH, "records": [dict(r, on_track=r["account"] == "Northpass Consulting") for r in TRUTH["records"]]}
    block = ("### 🟢 Northpass Consulting: $50.5K\n**Why:** 92% of licenses in use · QBR 3 days ago\n"
             "**Do:** Collect the signature early.\n\n---\n\n**Links**")
    links = f"- Moonridge: {U}006AAAAAAAAAAAAAA4\n- Northpass: {U}006AAAAAAAAAAAAAA5\n"
    good = GOOD.replace("---\n\n**Links**", block).replace(f"- Moonridge: {U}006AAAAAAAAAAAAAA4\n", links)
    return truth, good


def test_on_track_pick_needs_a_block_and_link():
    truth, good = _with_pick()
    truth["known_percents"] = truth["known_percents"] | {92}
    assert {c.name for c in grade(good, truth) if not c.passed} == set()
    # the old answer, with no On Track block, now fails
    assert "Why/Do block for each risky, ⚠️ or On Track pick" in {c.name for c in grade(GOOD, truth) if not c.passed}


def test_on_track_block_for_a_non_pick_is_caught():
    _, good = _with_pick()
    assert "Why/Do block for each risky, ⚠️ or On Track pick" in failed(good.replace("92%", "41%"))
