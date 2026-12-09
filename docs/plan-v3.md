# v3 Plan: more ways to predict renewal risk

**Goal:** catch more renewals before they slip, especially the ones that look fine inside Salesforce but are changing on the outside. The biggest of these is the customer getting acquired.

**Rules that don't change:**
- Every point still traces back to a Salesforce record.
- Code scores, Claude only writes.
- The generator plants every signal and records it in the answer key, so accuracy is tested, not assumed.

## What's new

| Signal | Points | Fires when | Where it comes from |
|---|---|---|---|
| `ACQUIRED` | **40** | The customer was acquired in the last 12 months | Account Event (Task) |
| `LAYOFFS` | 15 | The customer announced layoffs in the last 6 months | Account Event (Task) |
| `NEW_EXEC` | 10 | A new CFO, CRO or CIO started in the last 6 months | Account Event (Task) |
| `BUYER_LEFT` | 15 | The Economic Buyer contact role on this renewal or the original deal has left the company | Contact Roles + Contact `Left_Company__c` |
| `USAGE_FALLING` | 10 | 30-day usage is at least 15 points below the 180-day figure | Account usage fields |
| `ONE_CONTACT` | 10 | Only one active contact is named on the renewal, and the champion hasn't left (that case is already `CHAMPION_LEFT`) | Contact Roles |

**New strengths** (shown, never scored):
- `FUNDING`: the customer raised money in the last 12 months.
- `MADE_ACQUISITION`: the customer bought a company in the last 12 months, so there are new teams to roll out to.

**Why Acquired is 40:** reps report that an acquisition very often ends in a cancellation, because the new parent standardizes on its own tools. So 40 puts a renewal At Risk on its own, and any other sign ranks it higher. Only the customer *being* acquired counts. A customer doing the acquiring is a strength.

## Account Events: how real teams get them, and how the demo copies that

Data providers like ZoomInfo, Dun & Bradstreet, Apollo and Clay usually reach Salesforce in two ways:
1. **Enrichment fields** on the Account, overwritten on a schedule. An acquisition shows up as a new parent company.
2. **Alerts** (ZoomInfo calls them Scoops), routed by the provider's workflow tool, Clay or Zapier. A common pattern is a Task on the account, so the rep sees it on the activity timeline.

**The demo does the same thing with standard objects:**
- **Task Type "Account Event"**, plus one picklist field, `Event_Type__c`: Acquired, Made Acquisition, Layoffs, New Executive, Funding.
- **The rest is standard:** Subject holds the headline (e.g. "Acquired by Northwind Holdings"), Description holds the source link, and ActivityDate holds the event date.
- **Acquisitions** also set the standard **Parent Account** field to the acquirer, the way a hierarchy sync would.
- **The generator plays the provider.** In a real org, the provider's integration writes the same Tasks and fields, and the scoring code doesn't change.

**No new object, no new layout:** events appear on the Account's activity timeline automatically.

**Accuracy trap:** Account Event Tasks are not customer activity. `GONE_QUIET` and the `RECENT_TOUCH` strength must ignore them. Otherwise an "acquired" alert would make a silent account look engaged. A test covers this.

## What each reader gets

| Reader | Change |
|---|---|
| **Rep** | The event in "Why" with its date. The "Do" step is matched to the event. For Acquired: find out what the new parent uses, and get a meeting with its buyer before the renewal. |
| **Sales manager** | No change. Acquired renewals show up as At Risk, and as ⚠️ coaching points when the rep still says On Track. |
| **CRO + RevOps** | No change. Acquired renewals compete for the top 3 like any other. |
| **CS leader** | Also gets `USAGE_FALLING`, because CS can act on it before usage drops under 50%. |
| **Customer email** | Acquired: congratulate them and offer to help the new team get set up. **Layoffs: no email.** It's too sensitive for an automated draft; the rep handles it personally. |

## Checking the weights against outcomes

The point values are set by hand, and v3 adds 6 signals. Without a check, too many renewals could score At Risk and the brief would lose its value.

- The demo already has closed renewals (Renewed, Renewed - Downsell, Churned). The generator will give them a realistic signal history before they closed, including some "acquired, parent standardized elsewhere" churns.
- A small report shows, for each signal, how often it came before a churn or downsell, and how often it fired on a renewal that renewed fine.
- **Honest caveat:** in the demo, the outcomes are generated, so this proves the method rather than the numbers. In a real org, the same report runs on real history and is how the weights should be set.

## Steps

1. ✅ **Usage, buyer and contact signals:** `USAGE_FALLING`, `BUYER_LEFT` and `ONE_CONTACT`. They need no new data, only scoring, answer key, tests and rubric updates.
2. ✅ **Account Events in Salesforce:** the Task Type value, `Event_Type__c`, and the generator acting as the provider (events, Parent Account, answer key).
3. **Score the events:** `ACQUIRED`, `LAYOFFS`, `NEW_EXEC` and the two strengths, plus the event-specific Do steps and customer emails. Already done in step 2: event Tasks are excluded from activity (`risk.NOT_AN_EVENT`, guarded by a test), and `get_renewal_detail` lists them as `account_events`. What's left:
   - **Scoring (`risk.py`):** read Account Event Tasks per account in `_account_context`, then add the three signals and two strengths, with the event's subject and date in the detail. Windows are counted back from the as-of date: 12 months for Acquired, Funding and Made Acquisition; 6 months for Layoffs and New Executive.
   - **Answer key (`generate.py`):** turn the `events` column into signals and strengths using the same windows.
   - **Expect these changes in the demo data:**
     - Summit Ash Outfitters ($440.5K, renews Jan 2, acquired Feb 2026, rep says On Track) becomes At Risk with ⚠️ hidden risk. This is the headline example.
     - Nettlefield's acquisition is 14 months old, so it must not fire.
     - Zephyr and Clearwater gain `NEW_EXEC`; Evergale and Yellowpine gain `LAYOFFS`.
     - Orchard, Ember Software and Meridian gain a strength.
   - **Emails (`outreach.py`):** Acquired: congratulate them and offer to help the new team get set up. Layoffs: no talking point and never mention it; the rep handles it personally. New Executive: offer to introduce yourself to the new leader.
   - **Docs:** add the signals to `docs/risk-rubric.md`, the README rubric table and `CLAUDE.md`, then run the tests and both evals.
4. **Outcome check:** the closed-renewal history and the per-signal report.
5. **Evals and demo:**
   - Update the answer eval and delivery eval.
   - Add an "acquired overnight" option to `simulate_change.py`, so the demo shows a renewal jumping to At Risk.
   - Refresh the sample docs.

**Start smaller if needed:** ship `ACQUIRED` and `LAYOFFS` first (inside steps 2 and 3), then add the rest once those pass the evals.

**Roadmap:** the Agentforce view moves to v4.
