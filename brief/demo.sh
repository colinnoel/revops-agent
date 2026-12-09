#!/bin/zsh
# One-command proof that the proactive brief works end to end (about a minute, about $0.20):
#   1. record today's scores as the baseline (code only)
#   2. simulate an overnight change on a demo account (champion leaves + escalation opened)
#   3. produce the brief: Claude writes it, the code fact-checks it against Salesforce
#   4. undo the simulated change
# Runs in briefs/demo/, so it never touches real briefs or their baseline.
#
#   brief/demo.sh                   # run the demo and print the brief
#   brief/demo.sh --update-sample   # also refresh docs/sample-brief.md
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
DEMO_DIR="briefs/demo"
RUN=(uv run --quiet --project revops_mcp python brief/run_brief.py --dir "$DEMO_DIR" --no-notify)

rm -rf "$DEMO_DIR"; mkdir -p "$DEMO_DIR"
trap 'python3 scripts/demo-data/simulate_change.py --undo >/dev/null 2>&1 || true' EXIT

echo "1/4 Recording today's baseline..."
"${RUN[@]}" --baseline-only
echo "2/4 Simulating an overnight change..."
python3 scripts/demo-data/simulate_change.py
echo "3/4 Producing the brief (Claude writes it, code fact-checks it)..."
set +e; "${RUN[@]}"; RESULT=$?; set -e
echo "4/4 Undoing the simulated change..."
python3 scripts/demo-data/simulate_change.py --undo
trap - EXIT

BRIEF=$(ls -t "$DEMO_DIR"/*.md | head -1)
if [[ "${1:-}" == "--update-sample" && $RESULT -eq 0 ]]; then
  INSTANCE=$(sf org display --json 2>/dev/null | python3 -c "import json,sys;print(json.load(sys.stdin)['result']['instanceUrl'])")
  {
    echo "> **Sample output** from \`brief/demo.sh\` on $(date '+%B %-d, %Y'), using the seeded demo org. The overnight change was simulated. Record links point to a placeholder org."
    echo
    sed "s#${INSTANCE}#https://your-org.my.salesforce.com#g" "$BRIEF"
  } > docs/sample-brief.md
  echo "Updated docs/sample-brief.md"
fi
echo; echo "================ $BRIEF ================"; cat "$BRIEF"
exit $RESULT
