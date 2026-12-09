#!/bin/zsh
# Turn the daily renewal-risk brief on or off (macOS launchd; runs as you, on this Mac).
#
#   brief/schedule.sh install [HH:MM]   # weekdays at 08:00 by default
#   brief/schedule.sh status
#   brief/schedule.sh run-now           # trigger it once, right away
#   brief/schedule.sh uninstall
#
# If the Mac is asleep at brief time, the brief runs when it wakes. Output: briefs/, log: briefs/brief.log
set -euo pipefail

LABEL="com.revops-agent.brief"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DOMAIN="gui/$(id -u)"

case "${1:-}" in
  install)
    TIME="${2:-08:00}"; HOUR="${TIME%%:*}"; MINUTE="${TIME##*:}"
    mkdir -p "$ROOT/briefs" "$HOME/Library/LaunchAgents"
    DAYS=""
    for d in 1 2 3 4 5; do
      DAYS+="<dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>$((10#$HOUR))</integer><key>Minute</key><integer>$((10#$MINUTE))</integer></dict>"
    done
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>ProgramArguments</key><array>
    <string>$HOME/.local/bin/uv</string><string>run</string><string>--quiet</string>
    <string>--project</string><string>revops_mcp</string>
    <string>python</string><string>brief/run_brief.py</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
  <key>StartCalendarInterval</key><array>$DAYS</array>
  <key>StandardOutPath</key><string>$ROOT/briefs/brief.log</string>
  <key>StandardErrorPath</key><string>$ROOT/briefs/brief.log</string>
</dict></plist>
EOF
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "Scheduled: weekdays at $TIME. Briefs go to $ROOT/briefs/ (log: briefs/brief.log)."
    ;;
  status)
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      echo "Scheduled ($PLIST)."; ls -t "$ROOT/briefs/"*.md 2>/dev/null | head -3 | sed 's/^/  recent: /'
    else
      echo "Not scheduled."
    fi
    ;;
  run-now)
    launchctl kickstart "$DOMAIN/$LABEL" && echo "Started. Watch briefs/brief.log; a notification appears when it's done."
    ;;
  uninstall)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Schedule removed. Existing briefs in briefs/ are kept."
    ;;
  *)
    sed -n '2,9p' "$0"; exit 1 ;;
esac
