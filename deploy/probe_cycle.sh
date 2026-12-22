#!/usr/bin/env bash
set -u

PROBE_DIR="${PROBE_DIR:-/root/dsh/projects/tvbox-hub-probe}"
REMOTE="${PROBE_REMOTE:-git@github.com:ailin5204/tvbox-hub.git}"
INTERVAL="${PROBE_INTERVAL:-600}"
LOCK_FILE="${PROBE_LOCK:-/tmp/tvbox-hub-probe.lock}"

echo "[probe] daemon start $(date -u +%FT%TZ) dir=$PROBE_DIR interval=${INTERVAL}s"
while true; do
  echo "===== probe cycle $(date -u +%FT%TZ) ====="
  (
    flock -n 9 || { echo "[probe] previous cycle still running, skip"; exit 0; }
    if [ ! -d "$PROBE_DIR/.git" ]; then
      mkdir -p "$PROBE_DIR" || exit 1
      cd "$PROBE_DIR" || exit 1
      git init -q || exit 1
      git remote add origin "$REMOTE" 2>/dev/null || git remote set-url origin "$REMOTE"
      git fetch --depth 1 origin main || exit 1
      git checkout -q -B main FETCH_HEAD || exit 1
    else
      cd "$PROBE_DIR" || exit 1
      git fetch --depth 1 origin main >/dev/null 2>&1 || true
      # The probe checkout is disposable: always start from the published tip.
      git reset --hard origin/main >/dev/null 2>&1 || true
    fi
    mkdir -p logs
    python3 scripts/discover.py > logs/probe-last.log 2>&1
    timeout 180 python3 scripts/check.py >> logs/probe-last.log 2>&1
    cc=$?
    bc=1
    if [ "$cc" -eq 0 ]; then
      timeout 90 python3 scripts/build.py >> logs/probe-last.log 2>&1
      bc=$?
    fi
    python3 scripts/probe_summary.py >> logs/probe-last.log 2>&1
    sc=$?
    echo "[probe] check=$cc build=$bc summary=$sc summary_file=$PROBE_DIR/state/probe_summary.json"
    tail -n 2 logs/probe-last.log | sed 's/^/[probe] /'
  ) 9>"$LOCK_FILE"
  sleep "$INTERVAL"
done
