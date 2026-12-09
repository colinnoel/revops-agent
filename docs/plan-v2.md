# v2 Plan: the right brief to the right person

**Goal:** turn one brief into what each reader needs.
- **Slack** keeps the internal team informed.
- **Gmail** is used only to draft customer outreach, which a rep reviews and sends.

## Who gets what

| Reader | Channel | What they get |
|---|---|---|
| **Rep** | Slack DM | Their own at-risk deals, each with a "Do" step and a link to a ready-to-send customer email draft |
| **Sales manager** | Slack DM | Their team's deals grouped by rep; ⚠️ rep vs. data gaps flagged as coaching points |
| **CRO + RevOps** | Slack (shared) | Totals for this quarter and next, hidden-risk $, what changed, top 3 deals |
| **CS leader** | Slack DM | Only what CS can fix: low license usage and open escalations, with case numbers |
| **Customer contact** | Gmail **draft** | A short, human email from the rep, matched to the problem |

## Customer outreach drafts

| Warning sign | Draft |
|---|---|
| Champion left | Introduce yourself to the next-most-senior active contact and re-establish the relationship |
| Low usage | Offer an adoption or training session |
| Open escalation | Acknowledge it and share the plan and timeline for fixing it |
| Past due / slipping | Confirm the renewal timeline and next steps |
| Downsell | Offer a value review before the renewal |

**Guardrails:**
- **Never sent automatically.** The step that creates drafts can only create them. Sending, replying and forwarding are blocked.
- **Checked by code before saving.** No internal language reaches a customer (no risk scores, "at risk," rep status, or $ figures), and each draft goes only to a real, active contact at that account.
- **Demo contacts use `example.com`**, which can't receive email.

## Routing
- **In a real org:** the deal owner is the rep, and the owner's manager is the sales manager, both from Salesforce. A small settings file names the CRO, RevOps and the CS leader.
- **In the demo org:** a fictional sales team (4 reps, 2 managers, CRO, RevOps, CS leader) lives in a settings file, and each demo account is assigned a rep. The routing code is the same either way.

## Making the demo look like the real thing
- **A Slack workspace** with a "RevOps Agent" app, plus one channel per person standing in for their DM (e.g. `#to-rachel-sutton-rep`), so you can see exactly what each person would get.
- **`#revops-agent-log`** records every action the agent takes: messages posted and drafts created, with links.
- **Gmail drafts** land in Colin's mailbox (standing in for the rep's), addressed to the fictional customer contacts.

## Rollout guardrail
**Preview mode** comes first: everything goes to the demo channels and Colin's drafts only. Live routing to real people's DMs is one setting, flipped only on Colin's say-so. Gmail stays draft-only permanently.

## Steps
Status: ✅ all six steps done (2026-12-08).

1. ✅ **Set up delivery:** a Slack workspace and app (Colin), plus a check that Gmail drafts work from an automated run (done: they do).
2. ✅ **Fictional sales team** and owner assignment in the demo data.
3. ✅ **Routing in code:** who sees which deals, with tests.
4. ✅ **Per-reader Slack messages,** each fact-checked like the brief.
5. ✅ **Customer email drafts:** written, leak-checked, then saved to Gmail through a create-draft-only step.
6. ✅ **Evals and demo:** grade every message and draft, and update `brief/demo.sh` to show the full flow.
   Latest delivery eval: routing 9/9, Slack messages 24/24, customer emails 24/24.

**Added along the way:** Opportunity record types (New Sale and Renewal, each with its own stages and layout), contact roles as the source of truth for champions (the old `Contact.Champion__c` field was deleted), and a Contact Status column that shows when a champion has left.
