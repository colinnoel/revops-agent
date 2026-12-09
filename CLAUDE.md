# RevOps Agent

An LLM agent connected to Salesforce, Slack and Gmail. It finds churn/renewal risk and pipeline problems before anyone asks, then acts on them. The audience is sales leaders and RevOps. They want to know what changed, why it matters in dollars, and what to do now. They don't want raw data dumps.

## What matters (rank findings in this order)
1. **ARR at risk:** renewals marked at risk (downsell or delayed), renewals past their contract end date and still open, and churn signals. Always quantify: Prior ARR compared with the expected renewal amount.
2. **Forecast integrity:** pushed or past-due close dates, deals stuck in a stage, late-stage deals with no Next Step, and commit vs. best case.
3. **Pipeline health:** coverage by segment, deals created vs. won, win rate, and concentration in a few large deals.
4. **Hygiene that affects the numbers:** missing amounts, missing contacts or champions, stale opportunities.

## Output style
- Lead with the conclusion and dollar impact, then name the specific accounts or opps, then one recommended action each.
- Be brief: a Slack message should take about 10 seconds to read. Link records; don't paste tables of IDs.
- Group by owner or segment (SMB / Mid-Market / Enterprise) when the reader is a sales leader.

### Standard format for risk questions (renewals, deals, pipeline)
Use this layout every time:
1. **Headline** (`##`): total $ at risk and the count, e.g. `## $1.15M at risk this quarter (3 of 6 renewals)`.
2. **Summary table**, one row per record, sorted by risk: `| | Account | ARR | Renews | Rep says |`. 🔴 = At Risk, 🟡 = Watch, 🟢 = Healthy. Mark rep-vs-evidence disagreements with ⚠️ and explain the ⚠️ in one line under the table. For dollar totals, quote the tool's `hidden_risk` and `unsupported_flags` figures; never add them up yourself.
3. `---`, then one short block (`###`) for each 🔴, each 🟡, and each ⚠️ record:
   - Heading: `### 🔴 Account: $ARR` (show `$prior → $expected` for downsells).
   - `**Why:**` signals in a few words each, separated by `·`.
   - `**Do:**` one or two short sentences with the next action.
   - Skip healthy records that have no disagreement, except the tool's `on_track` picks (next step).
4. One block (`### 🟢 Account: $ARR`) for each renewal in the tool's `on_track` list (at most 2), after the risk blocks:
   - `**Why:**` its strengths in a few words each, separated by `·` (e.g. 92% of licenses in use · QBR 3 days ago · quote out · expanding +18%).
   - `**Do:**` one short step to close it cleanly or grow it (e.g. collect the signature early, ask for a reference).
   - No `on_track` list, no block. Never pick On Track examples yourself.
5. `---`, then **Links** (Cmd+double-click): one bare URL per record that has a block, labeled with a short account name. Apple Terminal can't render Markdown hyperlinks.

## Salesforce
- Org alias: `revops-demo` (the default org). Use the `sf` CLI for queries and loads.
- Demo data is tagged `Data_Source__c = 'Demo Data'` and has an upsert key in `Demo_External_Id__c`. Filter on the tag when the analysis should cover demo data only.
- Opportunity record types: **New Sale** (Discovery → Evaluation → Proposal → Negotiation) and **Renewal** (Renewal Planning → Value Review → Renewal Quote → Negotiation), each with its own layout; both close as Closed Won / Closed Lost.
- Renewal model: Opportunity `Type = 'Renewal'` (Renewal record type), with `Renewal_Status__c` (On Track, At Risk - Downsell, At Risk - Delayed, Renewed, Renewed - Downsell, Churned), `Original_Opportunity__c`, `Prior_ARR__c`, `Contract_Start_Date__c` and `Contract_End_Date__c`. Account `Segment__c`.
- Strengths (shown, never scored): 80%+ usage, a completed touch in the last 14 days, the champion still on the renewal, the quote out, expanding 5%+. They decide the On Track examples. See `docs/risk-rubric.md`.
- Risk signals: Account license utilization over the last 30, 90 and 180 days (`License_Utilization_30d__c`, `_90d__c`, `_180d__c`; only 30 days is scored, the others show the trend), the **Champion** and **Economic Buyer** contact roles (on the renewal or its original deal) plus Contact `Left_Company__c`, how many active contacts are on the renewal, open High-priority Cases, and completed Tasks. Scoring rules are in `docs/risk-rubric.md`, and the v1 plan is in `docs/plan-v1.md`.
- Account Events: data provider alerts (ZoomInfo, D&B, Clay...) are Tasks with `Type = 'Account Event'` and `Event_Type__c` (Acquired, Made Acquisition, Layoffs, New Executive, Funding); an acquirer is also the account's Parent Account. They are news about the company, never customer activity: activity rules exclude them. In the demo, `generate.py` plays the provider.
- State/Country picklists are on, so write addresses with `BillingCountryCode` and `BillingStateCode`.
- Metadata lives in `force-app/`. Deploy with `sf project deploy start --source-dir force-app`. Field access comes from the `RevOps_Demo_Data` permission set.

## RevOps MCP server (`revops_mcp/`)
- These are read-only tools registered in `.mcp.json`: `get_renewal_risk(period, segment?, as_of?)` and `get_renewal_detail(renewal, as_of?)`. Use their scores, dollar figures and reasons exactly as returned; don't recompute them.
- Scoring lives in `revops_mcp/risk.py`. Keep it in sync with `docs/risk-rubric.md`.
- Tests: `uv run --project revops_mcp pytest revops_mcp/tests`. The live-org tests use whatever date the demo data was loaded with (`scripts/demo-data/out/loaded_as_of.txt`).
- Answer eval: `uv run --project revops_mcp python evals/run_answer_eval.py` asks Claude the business question several times and grades each written answer against the answer key (`revops_mcp/grader.py`). It costs about $0.25 a run.

## Proactive brief (`brief/`)
- `uv run --project revops_mcp python brief/run_brief.py`: today's brief, with what changed, this quarter and next, and a fact-check before delivery. Saved in `briefs/` (gitignored).
- `uv run --project revops_mcp python brief/deliver.py [--dry-run]`: v2 routed delivery. Code scores and routes (`revops_mcp/routing.py`: rep, manager, CRO + RevOps, CS leader per `config/team.json`); Claude writes each Slack message and customer email; code fact-checks and leak-checks them; then it posts to the person's preview channel and creates Gmail drafts, logging every action to `#revops-agent-log`. A message or email that fails its check is never posted or drafted.
- `brief/demo.sh [--dry-run] [--update-sample]`: one-command proof of the full v2 flow. It sets a baseline, simulates an overnight change, delivers, and undoes the change. `--update-sample` refreshes `docs/sample-delivery.md`.
- Delivery eval: `uv run --project revops_mcp python evals/run_delivery_eval.py` grades routing against the answer key, and every Slack message and customer email over several runs. Nothing is posted or drafted.
- Slack: bot token in the macOS Keychain (service `revops-agent-slack`); the reviewer's Slack member ID in `config/local.json` (gitignored). Preview mode: messages go to the demo `#to-<person>` channels, not real DMs.
- Gmail: customer outreach only, **drafts only**, created by a run that is allowed nothing but `create_draft`. `briefs/gmail-drafts.json` records each draft so a rerun never duplicates one.
- `brief/schedule.sh install|status|run-now|uninstall`: optional daily run on this Mac. Not installed; the user doesn't want it on.

## Demo data
- `python3 scripts/demo-data/generate.py` deletes the tagged records, regenerates them as of today (or `--as-of YYYY-MM-DD`), reloads them, and writes `out/answer_key.csv` (the expected risk signals for each open renewal) and `out/loaded_as_of.txt`. Seed 42. Reload when the data gets stale, because activity dates are relative to the load date.
- `python3 scripts/demo-data/wipe.py` deletes the tagged records only. Never bulk-delete untagged records.

## Acting autonomously: guardrails
- **Do without asking:** read Salesforce, Slack and Gmail; analyze; draft messages; update tagged demo records.
- **Ask first, unless a standing rule explicitly allows it:** posting to Slack channels, sending email (create Gmail drafts instead), changing untagged or production records, and anything that reaches customers.
- Every action should be traceable: say what you changed and why, and link the record.
- Never commit credentials. `.sf/`, `.sfdx/`, auth URLs and keys are gitignored, and they must stay that way.
