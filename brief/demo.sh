#!/bin/zsh
# One-command proof of the whole v2 flow (about 2 minutes):
#   1. record today's renewal scores as the baseline (code only)
#   2. simulate an overnight change on a demo account (its champion leaves + an escalation is opened)
#   3. deliver: detect the change, route it, Claude writes each person's Slack message and the customer
#      email, code fact-checks / leak-checks everything, then post the Slack previews and create Gmail drafts
#   4. undo the simulated change
# Runs in briefs/demo/, so it never touches the real delivery baseline. Gmail drafts are never sent,
# and a draft already created today for the same email is reused, not duplicated.
#
#   brief/demo.sh                   # full demo: Slack previews + Gmail drafts
#   brief/demo.sh --dry-run         # same, but nothing is posted or drafted
#   brief/demo.sh --update-sample   # also refresh docs/sample-delivery.md
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
DEMO_DIR="briefs/demo"
DRY=""; SAMPLE=""
for a in "$@"; do
  case $a in --dry-run) DRY="--dry-run" ;; --update-sample) SAMPLE=1 ;; *) echo "unknown option $a"; exit 2 ;; esac
done
RUN=(uv run --quiet --project revops_mcp python brief/deliver.py --dir "$DEMO_DIR")

rm -rf "$DEMO_DIR"; mkdir -p "$DEMO_DIR"
trap 'python3 scripts/demo-data/simulate_change.py --undo >/dev/null 2>&1 || true' EXIT

echo "1/4 Recording today's baseline..."
"${RUN[@]}" --baseline-only
echo "2/4 Simulating an overnight change..."
python3 scripts/demo-data/simulate_change.py
ACCOUNT=$(python3 -c "import json;print(json.load(open('scripts/demo-data/out/simulated_change.json'))['account'])")
echo "3/4 Delivering (Claude writes, code checks, then Slack + Gmail)..."
set +e; "${RUN[@]}" $DRY --note "Demo: simulated overnight change at $ACCOUNT"; RESULT=$?; set -e
echo "4/4 Undoing the simulated change..."
python3 scripts/demo-data/simulate_change.py --undo
trap - EXIT

OUT=$(ls -d "$DEMO_DIR"/deliveries/* | tail -1)
if [[ -n "$SAMPLE" && $RESULT -eq 0 ]]; then
  uv run --quiet --project revops_mcp python - "$OUT" "$ACCOUNT" <<'EOF'
import glob, json, os, re, subprocess, sys
out, account = sys.argv[1], sys.argv[2]
inst = json.loads(subprocess.run(["sf", "org", "display", "--json"], capture_output=True, text=True).stdout)["result"]["instanceUrl"]
def clean(t):
    t = t.split("\n---\n")[0].replace(inst, "https://your-org.my.salesforce.com")
    t = re.sub(r"https://mail\.google\.com/[^|>\s]+", "https://mail.google.com/mail/#drafts", t)
    return re.sub(r"<([^|>]+)\|([^>]+)>", r"[\2](\1)", t)  # Slack links -> Markdown
read = lambda name: clean(open(os.path.join(out, name)).read())
rep_file = next(f for f in sorted(glob.glob(os.path.join(out, "to-*-rep.md"))) if account in open(f).read())
rep = os.path.basename(rep_file)[3:-7].replace("-", " ").title()
email = open(os.path.join(out, "customer-drafts.md")).read().split("\n## ")
email = next(e for e in email if e.lstrip("# ").startswith(account))
with open("docs/sample-delivery.md", "w") as f:
    f.write(f"> **Sample output** from `brief/demo.sh`: the overnight change at {account} (champion left, escalation "
            "opened) was simulated in the seeded demo org. Record links point to a placeholder org.\n\n"
            f"## CRO + RevOps (Slack)\n\n{read('to-cro-revops.md')}\n\n"
            f"## {rep}, the account rep (Slack)\n\n{read(os.path.basename(rep_file))}\n\n"
            f"## Customer email (Gmail draft, never sent)\n\n**To:** " + clean(email.split('\n')[0].split(' → ')[1]).split(' (from')[0]
            + "\n\n" + "\n".join(l for l in email.split("\n")[1:] if not l.startswith("Problems:")).strip() + "\n")
print("Updated docs/sample-delivery.md")
EOF
fi
echo; echo "Saved in $OUT"
exit $RESULT
