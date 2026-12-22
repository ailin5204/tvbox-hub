#!/usr/bin/env bash
set -u

BASE="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BASE" || exit 1
mkdir -p logs

if [ -f logs/probe-daemon.pid ] && kill -0 "$(cat logs/probe-daemon.pid)" 2>/dev/null; then
  echo "probe daemon already running pid=$(cat logs/probe-daemon.pid)"
  exit 0
fi

nohup setsid bash "$BASE/deploy/probe_cycle.sh" >> "$BASE/logs/probe-daemon.log" 2>&1 < /dev/null &
pid=$!
echo "$pid" > logs/probe-daemon.pid
echo "probe daemon started pid=$pid"
