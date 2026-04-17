#!/usr/bin/env bash
# .claude/skills/polybot-run/check_kill_switch.sh
# Exits non-zero if STOP file exists in project root.
if [ -f STOP ]; then
  echo "[KILL_SWITCH] STOP file present — aborting run."
  exit 1
fi
echo "[KILL_SWITCH] OK — no STOP file."
exit 0
