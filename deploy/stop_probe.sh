#!/usr/bin/env bash
set -u

BASE="$(cd "$(dirname "$0")/.." && pwd)"
if [ -f "$BASE/logs/probe-daemon.pid" ]; then
  pid="$(cat "$BASE/logs/probe-daemon.pid")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    echo "probe daemon stopped pid=$pid"
  else
    echo "probe daemon not running pid=$pid"
  fi
  rm -f "$BASE/logs/probe-daemon.pid"
else
  echo "probe daemon pid file not found"
fi
