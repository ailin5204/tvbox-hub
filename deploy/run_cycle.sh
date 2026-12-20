#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/.." || exit 1
INTERVAL="${CYCLE_INTERVAL:-900}"
LOG_DIR="logs"
mkdir -p "$LOG_DIR"

while true; do
  echo "===== cycle start $(date -u +%FT%TZ) ====="
  python3 scripts/discover.py
  python3 scripts/check.py
  python3 scripts/mirror_spider.py
  python3 scripts/build.py
  python3 scripts/build_python.py

  if git remote | grep -q .; then
    git add dist state sources/auto assets/spiders config/base.json 2>/dev/null || true
    if ! git diff --cached --quiet; then
      git -c user.name="tvbox-hub-bot" -c user.email="bot@users.noreply.github.com" \
        commit -m "chore: auto-update TVBox sources [skip ci]" || true
      git push || echo "[cycle] git push failed"
    fi
  fi

  echo "===== cycle done, sleeping ${INTERVAL}s ====="
  sleep "$INTERVAL"
done
