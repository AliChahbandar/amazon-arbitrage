#!/usr/bin/env bash
# Keep the dashboard (and its hourly deal finder) running on this Mac, starting at login and restarting
# if it stops. Uses a LaunchAgent in ~/Library/LaunchAgents. Nothing is installed until you run this.
#
#   scripts/keep_running_mac.sh install     start now and at every login
#   scripts/keep_running_mac.sh uninstall   stop it and remove the LaunchAgent
#   scripts/keep_running_mac.sh status      is it running?
#
# Logs go to data/dashboard.log. A sleeping Mac runs nothing: runs pick up again when it wakes.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="local.arbitrage-desk"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

case "${1:-}" in
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$DIR/data"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$DIR/run</string><string>serve</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/data/dashboard.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/dashboard.log</string>
</dict>
</plist>
EOF
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "Installed. The dashboard runs at http://127.0.0.1:8000 and looks for deals on its schedule."
    echo "Log: $DIR/data/dashboard.log"
    ;;
  uninstall)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Removed. Start the dashboard by hand with ./run serve."
    ;;
  status)
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then echo "Installed and loaded ($PLIST)."; else echo "Not installed."; fi
    ;;
  *)
    echo "Usage: $0 install | uninstall | status"; exit 1 ;;
esac
