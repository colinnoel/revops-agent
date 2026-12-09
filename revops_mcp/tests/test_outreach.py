"""Customer email guardrails: right recipient, no internal language. No Salesforce or Gmail needed."""
from outreach import leak_check, pick_recipient

PLAN = {"account": "Orchard Systems", "to": {"email": "theo.castillo@orchardsystems.example.com"},
        "allowed_cases": ["00001412"],
        "active_emails": ["theo.castillo@orchardsystems.example.com", "olivia.ellis@orchardsystems.example.com"]}
OTHERS = ["Orchard Systems", "Zephyr Retail Co"]
GOOD = {"subject": "Following up on case #00001412",
        "body": "Hi Theo, I'm personally following case #00001412. Could we find 20 minutes next week? Elena Fischer"}


def test_recipient_is_active_champion_else_most_senior():
    c = [{"Name": "Ava", "Title": "Director", "Email": "a@x.example.com", "is_champion": True, "Left_Company__c": True},
         {"Name": "Noah", "Title": "Head of Procurement", "Email": "n@x.example.com"},
         {"Name": "Lena", "Title": "CFO", "Email": "l@x.example.com"}]
    assert pick_recipient(c)["Name"] == "Lena"                       # champion left: most senior active contact
    c[1]["is_champion"] = True
    assert pick_recipient(c)["Name"] == "Noah"                       # active champion wins
    assert pick_recipient([c[0]]) is None                            # nobody active: no email


def test_clean_email_passes():
    assert leak_check(GOOD, PLAN, OTHERS, demo_only=True) == []


def test_internal_language_and_numbers_are_blocked():
    for body in ["Our data shows you're at risk of churn.", "Usage is at 26% of licenses.",
                 "Your $589,500 renewal is coming up.", "Since your champion left...",
                 "Re case #00009999", "Like Zephyr Retail Co, you could...", "Book time here: [link]"]:
        assert leak_check({"subject": "Hi", "body": body}, PLAN, OTHERS, demo_only=True), body


def test_wrong_recipient_is_blocked():
    bad = dict(PLAN, to={"email": "ava.underwood@orchardsystems.example.com"})   # left the company
    assert "recipient is not an active contact at this account" in leak_check(GOOD, bad, OTHERS, True)
    real = dict(PLAN, to={"email": "theo@orchard.com"}, active_emails=["theo@orchard.com"])
    assert leak_check(GOOD, real, OTHERS, demo_only=True)                         # demo: example.com only
    assert leak_check(GOOD, real, OTHERS, demo_only=False) == []


def test_draft_links_never_carry_the_users_email():
    from outreach import clean_url
    u = clean_url("https://mail.google.com/mail/?authuser=me@x.com#all?compose=thread-f:1%2Bmsg-a:r-2")
    assert u == "https://mail.google.com/mail/#all?compose=thread-f:1%2Bmsg-a:r-2" and "@" not in u


def test_customers_own_case_wording_is_allowed_but_ours_is_not():
    plan = dict(PLAN, case_subjects=["Integration errors after CRM upgrade"])
    theirs = {"subject": "Case #00001412", "body": "Hi Theo, about the integration errors after your CRM upgrade..."}
    assert leak_check(theirs, plan, OTHERS, True) == []
    ours = {"subject": "Hi", "body": "Our CRM shows you're at risk."}
    assert leak_check(ours, plan, OTHERS, True) == ["internal language: ['at risk']"]
    assert leak_check(theirs, PLAN, OTHERS, True)          # without that case, "CRM" is still blocked
