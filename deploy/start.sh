#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p logs

if ! command -v tmux >/dev/null 2>&1; then
  echo "tmux is required" >&2
  exit 1
fi

if ! tmux has-session -t tvbox-gateway 2>/dev/null; then
  tmux new-session -d -s tvbox-gateway -c "$ROOT" \
    "python3 server/gateway.py --host 0.0.0.0 --port ${GATEWAY_PORT:-18140} >> logs/gateway.log 2>&1"
  echo "started tmux session tvbox-gateway"
else
  echo "tvbox-gateway already running"
fi

if [ "${START_CYCLE:-1}" = "1" ]; then
  if ! tmux has-session -t tvbox-cycle 2>/dev/null; then
    tmux new-session -d -s tvbox-cycle -c "$ROOT" \
      "CYCLE_INTERVAL=${CYCLE_INTERVAL:-900} ./deploy/run_cycle.sh >> logs/cycle.log 2>&1"
    echo "started tmux session tvbox-cycle"
  else
    echo "tvbox-cycle already running"
  fi
fi
