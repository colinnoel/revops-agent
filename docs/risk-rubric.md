# Renewal Risk Rubric (v1)

**Plain-English summary:** each open renewal starts at 0 points. Each warning sign found in Salesforce adds points. **40 or more means At Risk.** 20–39 means Watch. Every point traces back to a specific record.

## Which renewals are in scope
Open renewal opportunities (`Type = 'Renewal'`) where either:
- the **renewal date** (`Contract_Start_Date__c`, the day the new term starts) falls in the current fiscal quarter, **or**
- the renewal date has already passed and the opp is still open (past-due renewals carry over).

## Warning signs

| Signal | Points | Fires when | Where it comes from |
|---|---|---|---|
| `PAST_DUE` | 30 | The renewal date has passed and the opp is still open | Opportunity |
| `SLIPPING` | 20 | The renewal date is still ahead, but the close date is after it, so the customer would lapse | Opportunity |
| `DOWNSELL` | 20 | The expected amount is at least 10% below Prior ARR | Opportunity |
| `LOW_USAGE` | 20 | The account used less than 50% of its licenses over the last 30 days | Account `License_Utilization_30d__c` |
| `CHAMPION_LEFT` | 15 | A contact with the **Champion** contact role on this renewal or on the original deal has left the company | Opportunity Contact Roles + Contact `Left_Company__c` |
| `BUYER_LEFT` | 15 | A contact with the **Economic Buyer** contact role on this renewal or on the original deal has left the company | Opportunity Contact Roles + Contact `Left_Company__c` |
| `ESCALATIONS` | 15 | The account has at least one open High-priority case | Case |
| `GONE_QUIET` | 10 | No completed activity on the account in the last 30 days | Task |
| `STALLED` | 10 | The renewal is due within 60 days but is still in an early stage (Renewal Planning or Value Review), so the quote hasn't gone out | Opportunity stage |
| `USAGE_FALLING` | 10 | 30-day usage is at least 15 points below the 180-day figure, even if it's still above 50% | Account `License_Utilization_30d__c` and `_180d__c` |
| `ONE_CONTACT` | 10 | At most one active contact is named on the renewal. It doesn't fire when the champion leaving is the reason, because `CHAMPION_LEFT` already covers that | Opportunity Contact Roles |

**Usage windows:** each account has license utilization over the last 30, 90 and 180 days. Only the 30-day figure is scored, because it's the current state. The 90- and 180-day figures appear next to it so a reader can tell a falling account (31% now, 62% six months ago) from one that has been low all along, or one that's recovering.

**Bands:** At Risk ≥ 40 · Watch 20–39 · Healthy < 20.

Two signals that each make sense on their own reach At Risk together. For example, low usage plus a downsell is 40, and slipping plus a departed champion plus going quiet is 45. A single signal on its own (except `PAST_DUE`) only reaches Watch.

## Strengths (why a renewal is on track)
Strengths are positive evidence. They **never change the score**: a renewal with no warning signs is Healthy either way. They explain *why* it's healthy, so a brief can show what good looks like, not just the absence of problems.

| Strength | Fires when | Where it comes from |
|---|---|---|
| `HIGH_USAGE` | 80% or more of licenses in use over the last 30 days | Account `License_Utilization_30d__c` |
| `RECENT_TOUCH` | A completed activity in the last 14 days | Task |
| `CHAMPION_ENGAGED` | A Champion contact role is on the renewal, and no champion has left | Opportunity Contact Roles + Contact `Left_Company__c` |
| `QUOTE_OUT` | The renewal is in Renewal Quote or Negotiation | Opportunity stage |
| `EXPANDING` | The expected amount is at least 5% above Prior ARR | Opportunity |

**On Track examples:** each quarter shows up to **2** renewals that have no warning signs at all (score 0), that the rep also calls On Track, and that have at least **3 strengths**. The biggest Prior ARR goes first. Code picks them; the agent only writes them up.

## The rep's call vs. the evidence
`Renewal_Status__c` is the rep's own judgment. It is **not** used in the score. The agent compares the two and calls out disagreements:
- **Hidden risk:** the rep says On Track, but the score is At Risk.
- **Unsupported flag:** the rep says At Risk, but the evidence scores Healthy.

## How accuracy is checked
The demo-data generator **plants** specific signals in each renewal and writes an answer key to `scripts/demo-data/out/answer_key.csv`. Evals compare the agent's results with that key. They check which renewals were flagged, the reasons given, the ARR at risk, each renewal's strengths, and the On Track picks.
