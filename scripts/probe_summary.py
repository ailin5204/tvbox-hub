#!/usr/bin/env python3
"""Summarize a sandbox probe run and flag critical regressions.

Runs inside the disposable probe checkout only. Never publishes or mutates the
main repository.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]


def load(rel: str, default: Any) -> Any:
    try:
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except Exception:
        return default


def main() -> int:
    now = datetime.now(timezone.utc).isoformat()
    feeds = load("state/feeds.json", {}) or {}
    health = load("state/health.json", {}) or {}
    build = load("state/last_build.json", {}) or {}
    full = load("dist/tvbox.json", {}) or {}
    lite = load("dist/tvbox-lite.json", {}) or {}
    fourk = load("dist/tvbox-4k.json", {}) or {}
    speed = load("dist/tvbox-speed.json", {}) or {}

    sites = full.get("sites") or []
    type_counts = dict(Counter(str(s.get("type")) for s in sites if isinstance(s, dict)))
    fourk_sites = fourk.get("sites") or []
    counts = health.get("counts") or {}
    problems = []

    if not build.get("ok"):
        problems.append(f"probe build failed: {build.get('errors')}")
    if len(sites) < 50:
        problems.append(f"full config too small: {len(sites)}")
    if any(s.get("type") in (0, 1) for s in sites if isinstance(s, dict)):
        problems.append("direct API site found in full config")
    if not any(s.get("key") == "quark_fast" for s in sites if isinstance(s, dict)):
        problems.append("quark_fast missing from full config")
    if len(fourk_sites) < 5:
        problems.append(f"4k config too small: {len(fourk_sites)}")
    if int(counts.get("ok") or 0) < 50:
        problems.append(f"healthy modules low: {counts.get('ok')}")

    quark_health = (health.get("modules") or {}).get("manual-python-quark-fast")
    if not isinstance(quark_health, dict) or quark_health.get("status") not in ("ok", "degraded"):
        problems.append("quark_fast health check is not ok")

    ok_feeds = int(feeds.get("ok_feeds") or 0)
    total_feeds = int(feeds.get("total_feeds") or 0)
    if total_feeds and ok_feeds == 0:
        problems.append("no upstream feeds reachable")

    summary: Dict[str, Any] = {
        "generated_at": now,
        "ok": not problems,
        "problems": problems,
        "feeds": {"ok": ok_feeds, "total": total_feeds},
        "health": counts,
        "build": {
            "ok": bool(build.get("ok")),
            "built_at": build.get("built_at"),
            "upstreams": build.get("upstreams"),
        },
        "published": {
            "full": len(sites),
            "full_types": type_counts,
            "lite": len(lite.get("sites") or []),
            "fourk": len(fourk_sites),
            "speed": len(speed.get("sites") or []),
            "quark_fast": any(s.get("key") == "quark_fast" for s in sites if isinstance(s, dict)),
        },
    }
    out = ROOT / "state" / "probe_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)
    print(
        f"[probe] ok={summary['ok']} feeds={ok_feeds}/{total_feeds} "
        f"healthy={counts.get('ok')} full={len(sites)} 4k={len(fourk_sites)} "
        f"problems={problems}"
    )
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
