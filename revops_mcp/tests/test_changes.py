"""'What changed' logic. No Salesforce needed."""
from changes import diff, headline


def rec(account, band, prior=100_000, signals=(), date="2027-01-15"):
    return {"account": account, "band": band, "score": 0, "prior_arr": prior, "renewal_date": date,
            "signals": sorted(signals)}


PREV = {
    "a": rec("Alpha", "Watch", 148_500, ["LOW_USAGE"]),
    "b": rec("Bravo", "At Risk", 50_000, ["ESCALATIONS", "LOW_USAGE"]),
    "c": rec("Charlie", "At Risk", 30_000, ["DOWNSELL", "LOW_USAGE"]),
    "d": rec("Delta", "Healthy"),
    "e": rec("Echo", "Healthy"),
}


def test_first_run_is_a_baseline():
    ch = diff(None, PREV)
    assert ch["baseline"] and headline(ch) == "First brief: baseline set"


def test_no_changes():
    ch = diff(PREV, PREV)
    assert ch["items"] == [] and headline(ch) == "No changes since the last brief"


def test_each_kind_of_change_in_priority_order():
    curr = {
        "a": rec("Alpha", "At Risk", 148_500, ["LOW_USAGE", "CHAMPION_LEFT"]),       # worsened
        "b": rec("Bravo", "At Risk", 50_000, ["ESCALATIONS", "LOW_USAGE", "PAST_DUE"]),  # same band, now past due
        "c": rec("Charlie", "Healthy", 30_000),                                       # improved
        "d": rec("Delta", "Healthy"),                                                 # unchanged
        "f": rec("Foxtrot", "At Risk", 80_500, ["ESCALATIONS", "CHAMPION_LEFT", "GONE_QUIET"]),  # entered window
        "g": rec("Golf", "Healthy"),                                                  # entered window, healthy: ignore
    }                                                                                 # "e" left the window
    ch = diff(PREV, curr)
    kinds = [k for k, _, _ in ch["items"]]
    assert kinds == ["NEW_AT_RISK", "NOW_PAST_DUE", "NEW_IN_WINDOW", "IMPROVED", "LEFT_WINDOW"]
    assert "new: CHAMPION_LEFT" in ch["items"][0][2]
    assert ch["new_at_risk_arr"] == 148_500 + 80_500
    assert headline(ch) == "3 renewal(s) newly at risk or past due, $229K newly at risk"


def test_only_improvements_is_not_alarming():
    curr = dict(PREV, c=rec("Charlie", "Healthy", 30_000))
    assert headline(diff(PREV, curr)) == "1 change(s), no new risk"
