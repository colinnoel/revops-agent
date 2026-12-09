# RevOps Agent

**An AI agent that finds revenue risk before anyone asks, and tells sales leaders what to do about it.**

It connects Claude to Salesforce, Slack, and Gmail. It reads the signals already sitting in the CRM, surfaces the deals that need attention, tells each person only what they need to act on, and drafts the customer outreach. Every finding comes with the dollar impact, the evidence, and a recommended next step.

---

## Why I'm building this

Most RevOps tooling is reactive. A leader has to know the right question, build the report, and read the dashboard, and by the time a renewal shows up as a problem, it's often already lost.

I want to flip that around:

- **Proactive, not prompted.** The agent watches the pipeline and raises risk on its own, instead of waiting for someone to ask.
- **Anticipates needs.** It knows what a sales leader cares about (ARR at risk, forecast integrity, pipeline health) and briefs them on it before the QBR, not after.
- **What reps say vs. what the data says.** Rep-entered fields like "On Track" are opinions. The agent compares them against real signals (usage, support escalations, champion changes, activity) and calls out where they disagree.

That last one is where a lot of the value lives: a renewal marked "On Track" with 41% license usage and no contact in two months is the one that churns quietly.

## The business goal

**Reduce churn and failed renewals by catching risk early enough to act on it.**

Renewals are the starting use case because the cost of a miss is concrete and the signals are measurable. If it works, the same approach extends to forecast integrity (slipped close dates, stalled late-stage deals) and pipeline health (coverage, concentration, hygiene).

I approach this with a product manager lens: sales leaders and reps are the customers, and the goal is to save them time, money, and headaches by handing them the answer, not the report.

---

## What it looks like

Asking *"Which renewals are at risk this quarter and why?"* against the demo org returns something like this (an example from one data load; the demo regenerates relative to the current date):

> ## $1.15M at risk this quarter (3 of 6 renewals)
>
> | | Account | ARR | Renews | Rep says |
> |---|---|---|---|---|
> | 🔴 | Orchard Systems | $589.5K | Nov 16 | On Track ⚠️ |
> | 🔴 | Summit Ash Outfitters | $440.5K | Dec 3 | At Risk |
> | 🔴 | Zephyr Retail Co | $116K | Nov 5 (past due) | At Risk |
> | 🟡 | Bramble Manufacturing | $31K | Dec 29 | On Track |
> | 🟢 | Moonridge Labs | $267.5K | Dec 22 | At Risk ⚠️ |
>
> ⚠️ = rep status and evidence disagree
>
> **🔴 Orchard Systems: $589.5K**
> **Why:** 41% license use · open High-priority case · no contact in 61 days
> **Do:** Book an exec call this week. Fix case #00001089 before signing.

The biggest risk of the quarter was marked On Track by the rep, and one "At Risk" flag had no evidence behind it at all. Both are exactly what a leader wants to know about.

### The proactive brief

Nobody has to ask. The brief opens with **what changed since the last one**, worked out in code, then covers this quarter and next. It's **fact-checked against live Salesforce data before delivery**, and a brief that fails isn't passed on.

See a real one: [docs/sample-brief.md](docs/sample-brief.md). It shows the brief catching an account that slipped to At Risk overnight, with a $54K renewal the rep still had marked On Track.

### Routed to the right people

One brief doesn't fit everyone. A rep needs their own deals and what to do today; a CRO needs the totals. So the agent splits it up:

| Who | Where | What they get |
|---|---|---|
| **Rep** | Slack DM | Only their deals that need action, each with a next step and a link to a ready-to-send customer email |
| **Sales manager** | Slack DM | Their team's deals by rep, with rep vs. data gaps flagged as coaching points |
| **CRO + RevOps** | Slack | Totals for this quarter and next, hidden risk in dollars, what changed, top 3 deals |
| **CS leader** | Slack DM | Only what CS can fix: low license usage and open escalations |
| **Customer** | Gmail **draft** | A short, human email from the rep, matched to the problem (new contact, adoption session, escalation follow-up) |

**Customer emails are drafts, never sent.** The step that saves them can only create drafts. Code checks each one before it's saved: no internal language (no scores, "at risk", "champion", dollar figures or percentages), and only to an active contact at that account. Slack messages are fact-checked the same way, so a message with a wrong number, someone else's deal, or a made-up link isn't posted.

See it: [docs/sample-delivery.md](docs/sample-delivery.md) shows the CRO update, the rep's message, and the customer email after a simulated overnight change.

Run the whole story with one command: `brief/demo.sh` (about 2 minutes). It sets a baseline, simulates a champion leaving overnight, routes the change to Slack, drafts the customer email in Gmail, and puts the data back. Add `--dry-run` to post and draft nothing.

---

## How it works

```
Salesforce ──▶ risk rubric (code) ──▶ routing (code) ──▶ Claude writes ──▶ fact-check (code) ──▶ Slack / Gmail drafts
                signals, points,       who sees           each message      every $, %, case,
                $ at risk              which deals        and email         link and recipient
```

On demand, Claude reaches the same scoring through a read-only MCP server, so a question in Claude Code gets the same numbers as the brief.

- **The math is code, not AI.** Scores, dates, and dollar figures come from fixed rules, so the same question always gets the same numbers.
- **Claude does the judgment and the writing.** It explains what matters, suggests the next step, and writes each message and customer email.
- **Code checks Claude's work.** Nothing reaches Slack or Gmail without passing a fact-check in plain code.
- **Every claim traces to a record.** Each reason points to a real case, contact, activity, or field in Salesforce.

### The risk rubric

Each open renewal starts at 0. Each warning sign adds points: **40+ is At Risk, 20 to 39 is Watch.**

| Signal | Points | | Signal | Points |
|---|---|---|---|---|
| Past due, still open | 30 | | Champion left | 15 |
| Close date after renewal date | 20 | | Open High-priority case | 15 |
| Downsell of 10% or more | 20 | | No activity in 30 days | 10 |
| Under 50% license use (last 30 days) | 20 | | Stalled in an early stage | 10 |
| Economic buyer left | 15 | | Usage down 15+ points vs. 180 days | 10 |
| | | | Only one contact on the renewal | 10 |

**Strengths** work the other way: high license use (80%+), a touch in the last 14 days, the champion still on the deal, the quote out, and expansion of 5% or more. They never change the score. They show *why* a renewal is on track, so each quarter can show up to two clean On Track examples (no warning signs, the rep agrees, and at least 3 strengths), picked by code.

Full definitions: [docs/risk-rubric.md](docs/risk-rubric.md)

---

## The demo environment

This runs against a real Salesforce Developer org, seeded to look like a B2B SaaS business:

- **50 accounts** across SMB, Mid-Market, and Enterprise, with **209 contacts** (including a product admin at every customer)
- **Two opportunity record types**, each with its own stages and page layout:
  - **New Sale** (120): Discovery, Evaluation, Proposal, Negotiation
  - **Renewal** (52, one for every closed-won deal): Renewal Planning, Value Review, Renewal Quote, Negotiation
- **394 contact roles** showing who was on each deal. The Champion on the original sale is the person to watch: when they leave, the renewal is left with only the customer's admin.
- **92 support cases** and **175 activities**, including **11 account events** from a stand-in data provider (acquisitions, layoffs, new executives, funding), with each acquirer linked as the Parent Account, plus a fictional sales team (4 reps, 2 managers, a CRO, and a CS leader) to route to

The data isn't just random. Each account is given a scenario (healthy, strong, watch, downsell, delayed, hidden risk, acquired, or false alarm), and the matching evidence is planted in Salesforce. That includes decoys the agent should ignore, like closed escalations and non-champions who left.

The generator also writes an **answer key**, so accuracy is tested, not assumed:

- **62 automated tests** check every rule at its edges, confirm the live org matches the answer key exactly (warning signs, strengths and On Track picks), and prove each check catches the mistake it's meant to catch.
- **An answer eval** asks Claude the actual business question several times and grades each written answer in plain code. It checks the right deals at the right risk level, every rep vs. data gap flagged, and no made-up numbers, accounts, or case numbers. **Latest: 4/4 passed.**
- **A delivery eval** runs the full v2 delivery several times and grades everything the agent would send. **Latest: routing 9/9, Slack messages 16/16, customer emails 14/14.**

Every demo record is tagged `Data_Source__c = 'Demo Data'`, so the whole dataset can be wiped and reloaded with one command.

---

## Status and roadmap

| | |
|---|---|
| ✅ **v1** | Renewal risk from Salesforce, on demand in Claude Code |
| ✅ **Proactive brief** | Flags what changed, fact-checks itself, and can run on a daily schedule (`brief/schedule.sh`) |
| ✅ **v2** | Routed to the right people in Slack (rep, manager, CRO + RevOps, CS leader), with customer outreach drafted in Gmail |
| 🔜 **v3** | More ways to predict risk: acquisitions, layoffs and new executives from a data provider, falling usage, the economic buyer leaving, renewals with only one contact, and a check of the weights against outcomes ([plan](docs/plan-v3.md)) |
| 🔜 **v4** | Agentforce view inside Salesforce, reusing the same rules |
| 💡 **Later** | Forecast integrity and pipeline health using the same approach |

**Guardrails:** the agent only reads Salesforce. Slack messages go to preview channels until I switch on live routing. Customer emails are only ever drafts, and a rep reviews and sends them. Anything that changes real records or reaches a customer needs a human first.

---

## Running it yourself

**You'll need:** the [Salesforce CLI](https://developer.salesforce.com/tools/salesforcecli), [uv](https://docs.astral.sh/uv/), [Claude Code](https://claude.com/claude-code), and a Salesforce org authorized with the CLI.

```bash
# 1. Deploy the custom fields and give yourself access
sf project deploy start --source-dir force-app --target-org <your-org>
sf org assign permset --name RevOps_Demo_Data --target-org <your-org>

# 2. Seed the demo data (re-runnable; wipes and reloads tagged records)
python3 scripts/demo-data/generate.py --target-org <your-org>

# 3. Run the tests, then grade Claude's written answers and deliveries
uv run --project revops_mcp pytest revops_mcp/tests
uv run --project revops_mcp python evals/run_answer_eval.py
uv run --project revops_mcp python evals/run_delivery_eval.py

# 4. Open Claude Code here, approve the "revops" server, and ask away
claude
```

**For Slack delivery:** create a free workspace, create an app from `config/slack-app-manifest.yaml`, and store its bot token in your Mac's Keychain (`security add-generic-password -a "$USER" -s revops-agent-slack -w <token>`). Gmail drafts use Claude Code's Gmail connector. Without either, `brief/demo.sh --dry-run` still runs everything except posting and drafting.

The defaults point to an org with the alias `revops-demo`. Set `REVOPS_ORG` in `.mcp.json` to use a different one. No credentials live in this repo, because the server borrows the Salesforce CLI's existing login.

### What's where

| Path | What it is |
|---|---|
| `revops_mcp/` | The MCP server and shared logic: Salesforce access, risk scoring, routing, messages, customer emails, checks, tests |
| `evals/` | Answer eval and delivery eval: Claude writes, code grades |
| `brief/` | The proactive brief (`run_brief.py`), routed delivery (`deliver.py`), one-command demo, optional daily schedule |
| `config/` | The fictional sales team and the Slack app manifest |
| `scripts/demo-data/` | Demo data generator, answer key, and wipe script |
| `force-app/` | Salesforce metadata: fields, record types, stages, layouts, record page, permission set |
| `docs/` | Risk rubric, v1 and v2 plans, sample brief and sample delivery |
| `CLAUDE.md` | How the agent should think, write, and behave |

---

Built by Colin Noel with Claude Code. Questions or ideas? Open an issue, I'd love to hear them!
