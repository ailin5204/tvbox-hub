#!/usr/bin/env python3
"""Merge the user's own Python-spider repositories into one stable TVBox config.

Output: dist/tvbox-python.json
Note: these sites require a TVBox build that supports Python spiders (.py).
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

from common import ROOT, fetch_json, http_request, load_json, now_iso, save_json

REPOS_FILE = ROOT / "feeds" / "python_repos.json"
DIST_DIR = ROOT / "dist"
HEALTH_OUT = DIST_DIR / "tvbox-python-health.json"


def norm_name(name: str) -> str:
    s = (name or "").lower()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def url_alive(url: str, timeout: float = 8.0) -> Dict[str, Any]:
    r = http_request(url, timeout=timeout, headers={"Range": "bytes=0-2047"}, max_bytes=2048)
    return {"ok": bool(r["ok"]), "status": r["status"], "elapsed_ms": r["elapsed_ms"], "error": r["error"]}


def main() -> int:
    cfg = load_json(REPOS_FILE, {}) or {}
    repos = [r for r in cfg.get("repos") or [] if isinstance(r, dict) and r.get("url")]
    if not repos:
        print("[python] no repos configured", file=sys.stderr)
        return 1

    merged: List[Dict[str, Any]] = []
    seen_names = set()
    seen_apis = set()
    used_keys = set()
    report: Dict[str, Any] = {"generated_at": now_iso(), "repos": [], "sites": {}}
    fetched: List[Dict[str, Any]] = []

    for repo in repos:
        data, meta = fetch_json(repo["url"], timeout=15)
        rec = {
            "name": repo.get("name") or repo["url"],
            "url": repo["url"],
            "ok": isinstance(data, dict),
            "http_status": meta.get("http_status"),
            "error": meta.get("error"),
            "sites": 0,
        }
        if not isinstance(data, dict):
            report["repos"].append(rec)
            print(f"[python] {rec['name']}: fetch failed: {rec['error']}", file=sys.stderr)
            continue
        sites = [s for s in data.get("sites") or [] if isinstance(s, dict)]
        rec["sites"] = len(sites)
        report["repos"].append(rec)
        for site in sites:
            tv = dict(site)
            api = str(tv.get("api") or "")
            if not api.startswith(("http://", "https://")):
                continue
            nn = norm_name(str(tv.get("name") or ""))
            if (nn and nn in seen_names) or api in seen_apis:
                continue
            if nn:
                seen_names.add(nn)
            seen_apis.add(api)
            key = str(tv.get("key") or f"py_{len(merged)}")
            base_key = key
            n = 2
            while key in used_keys:
                key = f"{base_key}_{n}"
                n += 1
            used_keys.add(key)
            tv["key"] = key
            merged.append(tv)
            fetched.append({"key": key, "name": tv.get("name", ""), "api": api, "repo": rec["name"]})

    print(f"[python] merged sites={len(merged)} from {len(repos)} repos")

    # Verify each .py endpoint is reachable (jsDelivr/GitHub raw).
    alive = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(url_alive, item["api"]): item for item in fetched}
        for fut in concurrent.futures.as_completed(futs):
            item = futs[fut]
            try:
                res = fut.result()
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            report["sites"][item["key"]] = {
                "name": item["name"],
                "repo": item["repo"],
                "url": item["api"],
                **res,
            }
            if res.get("ok"):
                alive += 1
    print(f"[python] endpoints alive={alive}/{len(fetched)}")

    out = {
        "sites": merged,
        "warningText": "自维护 Python 源合集，需要支持 Python spider 的 TVBox 版本；网络收集，仅供学习测试",
    }
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    save_json(DIST_DIR / "tvbox-python.json", out)
    report["published"] = {"sites": len(merged), "alive": alive}
    save_json(HEALTH_OUT, report)
    return 0 if merged else 1


if __name__ == "__main__":
    raise SystemExit(main())
