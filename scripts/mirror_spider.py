#!/usr/bin/env python3
"""Mirror the active feed's spider jar into assets/spiders by MD5."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

from common import (
    ROOT,
    http_request,
    load_json,
    md5_file,
    now_iso,
    parse_spider_field,
    save_json,
)

STATE_FEEDS = ROOT / "state" / "feeds.json"
SETTINGS_FILE = ROOT / "config" / "settings.json"
SPIDER_DIR = ROOT / "assets" / "spiders"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="", help="explicit spider URL to mirror")
    ap.add_argument("--md5", default="", help="expected md5 (optional)")
    ap.add_argument("--from-file", default="", help="copy a local spider file instead of downloading")
    ap.add_argument("--timeout", type=float, default=40.0)
    args = ap.parse_args()

    state = load_json(STATE_FEEDS, {}) or {}
    feeds: List[Dict[str, Any]] = [
        f for f in state.get("feeds") or [] if isinstance(f, dict) and f.get("ok") and f.get("spider_url")
    ]
    feeds.sort(key=lambda f: (-int(f.get("priority", 0)), str(f.get("id"))))
    sources: List[Dict[str, Any]] = []
    if args.url:
        url, md5 = parse_spider_field(args.url)
        if args.md5:
            md5 = args.md5.lower()
        sources.append({"feed_id": "manual", "spider_url": url, "spider_md5": md5, "spider": args.url})
    else:
        for f in feeds:
            sources.append(f)

    SPIDER_DIR.mkdir(parents=True, exist_ok=True)
    index_path = SPIDER_DIR / "index.json"
    index = load_json(index_path, {"spiders": {}}) or {"spiders": {}}
    if not isinstance(index.get("spiders"), dict):
        index["spiders"] = {}

    added = 0
    for src in sources:
        url = src.get("spider_url") or ""
        md5 = (src.get("spider_md5") or "").lower() or None
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            if url:
                print(f"[mirror] skip non-http spider url for {src.get('feed_id')}: {url!r}")
            continue
        target = SPIDER_DIR / f"{md5}.jpg" if md5 else SPIDER_DIR / "spider.jpg"
        if target.exists() and md5 and md5_file(target) == md5:
            print(f"[mirror] cached {target.name} md5={md5}")
            index["spiders"][md5] = {
                "file": target.name,
                "md5": md5,
                "source_url": url,
                "feed_id": src.get("feed_id"),
                "size": target.stat().st_size,
                "updated_at": index["spiders"].get(md5, {}).get("updated_at", now_iso()),
                "checked_at": now_iso(),
            }
            continue

        data = None
        if args.from_file and src.get("feed_id") == "manual":
            p = Path(args.from_file)
            if p.exists():
                data = p.read_bytes()
        if data is None:
            try:
                r = http_request(url, timeout=args.timeout, max_bytes=32 * 1024 * 1024)
            except Exception as e:
                print(f"[mirror] download error {url}: {type(e).__name__}: {e}", file=sys.stderr)
                r = {"ok": False, "error": str(e), "body": b""}
            if r["ok"]:
                data = r["body"]
            else:
                print(f"[mirror] download failed {url}: {r['error']}", file=sys.stderr)
        if not data:
            if target.exists():
                print(f"[mirror] keeping existing {target.name}")
                continue
            continue
        import hashlib

        got = hashlib.md5(data).hexdigest()
        if md5 and got != md5:
            print(f"[mirror] md5 mismatch for {url}: expected={md5} got={got}", file=sys.stderr)
            # Keep the file under its actual hash only if the expected file is absent.
            if target.exists():
                continue
            md5 = got
            target = SPIDER_DIR / f"{md5}.jpg"
        elif not md5:
            md5 = got
            target = SPIDER_DIR / f"{md5}.jpg"
        target.write_bytes(data)
        added += 1
        index["spiders"][md5] = {
            "file": target.name,
            "md5": md5,
            "source_url": url,
            "feed_id": src.get("feed_id"),
            "size": len(data),
            "updated_at": now_iso(),
            "checked_at": now_iso(),
        }
        print(f"[mirror] saved {target.name} size={len(data)} md5={md5}")

    index["updated_at"] = now_iso()
    save_json(index_path, index)
    print(f"[mirror] total={len(index['spiders'])} added={added}")
    # 星幕影院预置片库：超过 6 小时才刷新，失败不影响主流水线
    try:
        import json as _json
        import subprocess
        import sys
        import time as _time
        from pathlib import Path as _Path

        _cat = _Path(__file__).resolve().parent.parent / "dist" / "watch-catalog-0.json"
        _age = _time.time() - _json.loads(_cat.read_text(encoding="utf-8"))["generated_at"]
        if _age > 6 * 3600:
            subprocess.run(
                [sys.executable, str(_Path(__file__).parent / "watch_catalog.py")],
                timeout=900, check=False,
            )
    except Exception as e:
        print(f"[watch-catalog] skip: {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
