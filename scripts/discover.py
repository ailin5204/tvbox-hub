#!/usr/bin/env python3
"""Fetch configured public TVBox feeds and build a deduplicated source catalog.

The catalog keeps each site's original TVBox definition plus probe metadata.
Sites that appear in several feeds become one module with fallback entries.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Tuple

from common import (
    ROOT,
    fetch_json,
    load_json,
    merge_url_params,
    normalize_api_identity,
    now_iso,
    parse_spider_field,
    safe_slug,
    save_json,
    sha256_bytes,
    slug_hash,
)

FEEDS_FILE = ROOT / "feeds" / "feeds.json"
SETTINGS_FILE = ROOT / "config" / "settings.json"
AUTO_FILE = ROOT / "sources" / "auto" / "sites.json"
OVERRIDES_FILE = ROOT / "sources" / "overrides.json"
STATE_FEEDS = ROOT / "state" / "feeds.json"


def load_feeds() -> List[Dict[str, Any]]:
    data = load_json(FEEDS_FILE, {}) or {}
    feeds = data.get("feeds", data if isinstance(data, list) else [])
    out = []
    for f in feeds:
        if not isinstance(f, dict) or not f.get("enabled", True):
            continue
        if not f.get("url"):
            continue
        out.append(
            {
                "id": safe_slug(str(f.get("id") or f.get("name") or f["url"]), 32),
                "name": str(f.get("name") or f.get("id") or f["url"]),
                "url": str(f["url"]),
                "priority": int(f.get("priority", 50)),
                "role": str(f.get("role") or "fallback"),
                "cache_path": str(f.get("cache_path") or ""),
            }
        )
    out.sort(key=lambda x: (-x["priority"], x["id"]))
    return out


def fetch_feed(feed: Dict[str, Any], timeout: float) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    data, meta = fetch_json(feed["url"], timeout=timeout)
    cache_fallback = False
    if not isinstance(data, dict) and feed.get("cache_path"):
        cache_file = ROOT / feed["cache_path"]
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                meta["ok"] = True
                meta["error"] = None
                cache_fallback = True
            except Exception:
                pass
    record = {
        "id": feed["id"],
        "name": feed["name"],
        "url": feed["url"],
        "priority": feed["priority"],
        "role": feed["role"],
        "fetched_at": now_iso(),
        "ok": False,
        "http_status": meta.get("http_status"),
        "elapsed_ms": meta.get("elapsed_ms"),
        "error": meta.get("error"),
        "cache_fallback": cache_fallback,
        "sha256": meta.get("sha256"),
        "sites_count": 0,
        "spider": "",
        "spider_url": "",
        "spider_md5": None,
        "spider_key": "",
        "wallpaper": "",
        "logo": "",
        "parses": [],
        "lives": [],
        "rules": [],
        "ads": [],
        "doh": [],
        "headers": [],
        "flags": [],
        "ijk": [],
    }
    if not isinstance(data, dict):
        record["error"] = record["error"] or "not a JSON object"
        return record, []
    sites = data.get("sites")
    if not isinstance(sites, list):
        record["error"] = "missing sites array"
        return record, []
    sites = [s for s in sites if isinstance(s, dict)]
    spider_raw = str(data.get("spider") or "")
    spider_url, spider_md5 = parse_spider_field(spider_raw)
    spider_key = spider_md5 or (slug_hash(spider_url, 12) if spider_url else "")
    record.update(
        {
            "ok": bool(sites) or bool(data),
            "sites_count": len(sites),
            "spider": spider_raw,
            "spider_url": spider_url,
            "spider_md5": spider_md5,
            "spider_key": spider_key,
            "wallpaper": str(data.get("wallpaper") or ""),
            "logo": str(data.get("logo") or ""),
            "parses": data.get("parses") or [],
            "lives": data.get("lives") or [],
            "rules": data.get("rules") or [],
            "ads": data.get("ads") or [],
            "doh": data.get("doh") or [],
            "headers": data.get("headers") or [],
            "flags": data.get("flags") or [],
            "ijk": data.get("ijk") or [],
        }
    )
    return record, sites


def build_probe(site: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    stype = site.get("type")
    api = str(site.get("api") or "")
    ext = site.get("ext")
    ext_url = ext.strip() if isinstance(ext, str) and ext.strip().startswith(("http://", "https://")) else None
    if stype == 1 and api.startswith(("http://", "https://")):
        return {
            "type": "maccms",
            "base_url": api,
            "keyword": settings.get("default_keyword", "斗罗"),
            "speed_test": bool(settings.get("speed_test", True)),
            "require_speed": bool(settings.get("require_speed", False)),
        }
    if stype == 3:
        return {"type": "spider", "ext_url": ext_url, "optional": True}
    if api.startswith(("http://", "https://")):
        return {"type": "http", "url": api, "optional": True}
    if ext_url:
        return {"type": "http", "url": ext_url, "optional": True}
    return {"type": "spider", "ext_url": None, "optional": True}


def site_identity(site: Dict[str, Any]) -> str:
    stype = site.get("type")
    key = str(site.get("key") or site.get("api") or site.get("name") or "").strip()
    api = str(site.get("api") or "").strip()
    if stype == 1 and api.startswith(("http://", "https://")):
        return "api:" + normalize_api_identity(api)
    if stype == 3:
        return "spider:" + key.lower()
    return f"site:{stype}:{(key or api).lower()}"


def candidate_for(site: Dict[str, Any], feed: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "feed_id": feed["id"],
        "feed_name": feed["name"],
        "feed_priority": feed["priority"],
        "feed_role": feed["role"],
        "spider_key": feed.get("spider_key", ""),
        "spider_url": feed.get("spider_url", ""),
        "spider_md5": feed.get("spider_md5"),
        "tvbox": site,
        "probe": build_probe(site, settings),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    settings = load_json(SETTINGS_FILE, {}) or {}
    feeds = load_feeds()
    if not feeds:
        print("[discover] no enabled feeds configured", file=sys.stderr)
        return 1

    records: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(fetch_feed, f, args.timeout): f for f in feeds}
        feed_sites: Dict[str, List[Dict[str, Any]]] = {}
        for fut in concurrent.futures.as_completed(futs):
            feed = futs[fut]
            try:
                rec, sites = fut.result()
            except Exception as e:
                rec = {
                    "id": feed["id"],
                    "name": feed["name"],
                    "url": feed["url"],
                    "priority": feed["priority"],
                    "role": feed["role"],
                    "fetched_at": now_iso(),
                    "ok": False,
                    "error": f"{type(e).__name__}: {e}",
                    "sites_count": 0,
                }
                sites = []
            records.append(rec)
            if rec.get("ok"):
                feed_sites[feed["id"]] = sites
    records.sort(key=lambda r: (-int(r.get("priority", 0)), r.get("id", "")))

    # Iterate feeds in priority order so the first occurrence becomes primary.
    feed_by_id = {r["id"]: r for r in records if r.get("ok")}
    grouped: Dict[str, List[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]]] = {}
    for rec in records:
        if not rec.get("ok"):
            continue
        for site in feed_sites.get(rec["id"], []):
            if not isinstance(site, dict):
                continue
            identity = site_identity(site)
            order = feed_sites[rec["id"]].index(site)
            grouped.setdefault(identity, []).append((site, rec, build_probe(site, settings), order))

    existing = (load_json(AUTO_FILE, {}) or {}).get("sites", {})
    overrides = load_json(OVERRIDES_FILE, {}) or {}
    if isinstance(overrides, list):
        overrides = {}
    now = now_iso()
    modules: Dict[str, Any] = {}
    seen_ids = set()
    for identity, occurrences in grouped.items():
        site0, rec0, probe0, order0 = occurrences[0]
        key = str(site0.get("key") or site0.get("api") or site0.get("name") or identity)
        mid = f"t{site0.get('type', 9)}-{safe_slug(key, 28)}-{slug_hash(identity, 10)}"
        if mid in seen_ids:
            mid += "-" + slug_hash(json.dumps(occurrences[0][0], sort_keys=True, ensure_ascii=False), 4)
        seen_ids.add(mid)

        candidates: List[Dict[str, Any]] = []
        seen_tvbox = set()
        for site, rec, probe, order in occurrences:
            tv = json.dumps(site, sort_keys=True, ensure_ascii=False)
            if tv in seen_tvbox:
                continue
            seen_tvbox.add(tv)
            candidates.append(
                {
                    "feed_id": rec["id"],
                    "feed_name": rec["name"],
                    "feed_priority": rec["priority"],
                    "feed_role": rec["role"],
                    "spider_key": rec.get("spider_key", ""),
                    "spider_url": rec.get("spider_url", ""),
                    "spider_md5": rec.get("spider_md5"),
                    "tvbox": site,
                    "probe": probe,
                    "order": order,
                }
            )
        candidates.sort(key=lambda c: (-int(c["feed_priority"]), c["feed_id"]))

        old = existing.get(mid, {}) if isinstance(existing, dict) else {}
        ov = overrides.get(mid) or overrides.get(key) or {}
        module = {
            "id": mid,
            "name": str(site0.get("name") or key),
            "identity": identity,
            "site_key": key,
            "type": site0.get("type"),
            "order": min(c.get("order", 9999) for c in candidates),
            "first_seen": old.get("first_seen", now),
            "last_seen": now,
            "priority": int(ov.get("priority", candidates[0]["feed_priority"])),
            "role": "primary" if any(c.get("feed_role") == "primary" for c in candidates) else "fallback",
            "enabled": bool(ov.get("enabled", old.get("enabled", True))),
            "tags": ov.get("tags", old.get("tags", [])),
            "feeds_seen": sorted({c["feed_id"] for c in candidates}),
            "spider_key": candidates[0].get("spider_key", ""),
            "primary": candidates[0],
            "fallbacks": candidates[1:],
        }
        modules[mid] = module

    for mid, old in existing.items() if isinstance(existing, dict) else []:
        if mid not in modules:
            continue

    save_json(
        AUTO_FILE,
        {
            "generated_at": now,
            "count": len(modules),
            "sites": dict(sorted(modules.items())),
        },
    )
    save_json(
        STATE_FEEDS,
        {
            "generated_at": now,
            "feeds": records,
            "ok_feeds": sum(1 for r in records if r.get("ok")),
            "total_feeds": len(records),
        },
    )

    ok_feeds = [r for r in records if r.get("ok")]
    print(
        f"[discover] feeds ok={len(ok_feeds)}/{len(records)} "
        f"modules={len(modules)} primary={sum(1 for m in modules.values() if m['role']=='primary')} "
        f"fallback={sum(1 for m in modules.values() if m['role']=='fallback')}"
    )
    for r in records:
        flag = "OK " if r.get("ok") else "ERR"
        print(
            f"  [{flag}] {r['id']:<22} priority={r.get('priority')} "
            f"sites={r.get('sites_count', 0)} http={r.get('http_status')} "
            f"ms={r.get('elapsed_ms')} {r.get('error') or ''}".rstrip()
        )
    return 0 if ok_feeds else 1


def _refresh_watch_catalog() -> None:
    """星幕影院片库每 6 小时刷新一次；失败不影响主流水线。"""
    try:
        import time as _time
        idx = ROOT / "dist" / "watch-index.json"
        if idx.exists():
            generated = json.loads(idx.read_text(encoding="utf-8")).get("generated_at", 0)
            if _time.time() - float(generated) < 6 * 3600:
                print("[watch] catalog fresh, skip")
                return
        print("[watch] refreshing catalog")
        import watch_catalog
        watch_catalog.main()
    except Exception as exc:  # noqa: BLE001
        print(f"[watch] catalog refresh failed: {exc}")


if __name__ == "__main__":
    _code = main()
    _refresh_watch_catalog()
    raise SystemExit(_code)
