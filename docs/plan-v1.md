# v1 Plan: "Which renewals are at risk this quarter, and why?"

**Scope:** Salesforce only, using the demo data. No Slack or Gmail yet.

## Architecture: Claude + a small custom MCP server
```
Claude (Claude Code) ──MCP──▶ revops_mcp server (Python, read-only) ──sf CLI──▶ Salesforce (revops-demo)
                                   └─ scores renewals using docs/risk-rubric.md
```
- **The server computes the facts.** It decides which renewals are in scope, which warning signs fire, and the points and ARR. This is plain code, so it's testable and every answer can be traced to records.
- **Claude does the judgment and writing.** It ranks the risks, explains them in plain English, compares the evidence with the rep's own status, and recommends one action per deal.
- **Why not Agentforce yet?** The end goal works across Salesforce, Slack and Gmail and runs on a schedule, which suits an external agent. Agentforce comes in v3 as an in-Salesforce view that reuses the same scoring rules.

## Steps
1. ✅ **Rubric:** 8 warning signs with points, and At Risk at 40 points or more. See [risk-rubric.md](risk-rubric.md).
2. ✅ **Demo data with planted signals:** license utilization, champion departures, cases, activity, and the rep's status kept separate from the evidence. The generator writes an answer key, and an independent check confirmed all 36 open renewals in the org match it.
3. ✅ **MCP server:** in `revops_mcp/`, with two read-only tools. `get_renewal_risk(period)` returns scored renewals with reasons, and `get_renewal_detail(renewal)` returns the evidence for one renewal. It reuses the `sf` CLI login, so no secrets go in the repo. Tests cover rule edge cases and check the live org against the answer key.
4. ✅ **Answer format:** a headline with the $ at risk, a summary table, then a short Why/Do block for each risky deal, then links. The format is defined in `CLAUDE.md` under "Standard format for risk questions".
5. ✅ **Answer eval:** `evals/run_answer_eval.py` asks Claude the question headless (only the two read-only tools, no file access) and grades the written answer in plain code. It checks the headline $, the risk level of every deal, the ⚠️ flags, the Why/Do blocks, links, and that every $, %, and case number is real. 6/6 answers passed, for this quarter and next.
6. ✅ **Proactive brief:** `brief/run_brief.py` works out what changed since the last brief (in code), has Claude write the brief for this quarter and next, and fact-checks it against live Salesforce before delivery. `brief/demo.sh` proves the loop in one command, and `brief/schedule.sh` can run it daily on a Mac (optional). Sample: [sample-brief.md](sample-brief.md).

**Later:** v2 routes each brief to the right reader: the **rep** (their deals), the **sales manager** (their team, grouped by rep), the **CRO + RevOps** (totals and hidden-risk $), and the **CS leader** (usage and escalations). Delivery is via Slack and Gmail, as drafts to Colin first. v3 adds an Agentforce view in Salesforce.
