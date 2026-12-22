#!/usr/bin/env python3
"""Probe source modules and write state/health.json."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common import (
    ROOT,
    fetch_json,
    http_request,
    load_json,
    merge_url_params,
    now_iso,
    save_json,
)

SETTINGS_FILE = ROOT / "config" / "settings.json"
AUTO_FILE = ROOT / "sources" / "auto" / "sites.json"
MANUAL_DIR = ROOT / "sources" / "manual"
STATE_FEEDS = ROOT / "state" / "feeds.json"
HEALTH_FILE = ROOT / "state" / "health.json"

_URL_CACHE: Dict[str, Dict[str, Any]] = {}
_URL_CACHE_LOCK = threading.Lock()


def load_modules() -> Dict[str, Dict[str, Any]]:
    modules: Dict[str, Dict[str, Any]] = {}
    auto = load_json(AUTO_FILE, {}) or {}
    for mid, mod in (auto.get("sites") or {}).items():
        if isinstance(mod, dict):
            mod = dict(mod)
            mod.setdefault("id", mid)
            modules[mid] = mod
    if MANUAL_DIR.exists():
        for p in sorted(MANUAL_DIR.glob("*.json")):
            data = load_json(p, {}) or {}
            items = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict) and isinstance(data.get("modules"), list):
                items = data["modules"]
            elif isinstance(data, dict) and data.get("id"):
                items = [data]
            for mod in items:
                if not isinstance(mod, dict):
                    continue
                mid = str(mod.get("id") or (p.stem if len(items) == 1 else p.stem + "-" + str(len(modules))))
                mod = dict(mod)
                mod["id"] = mid
                mod.setdefault("manual", True)
                modules[mid] = mod
    return modules


def active_feed_info() -> Tuple[Optional[str], Dict[str, Dict[str, Any]]]:
    state = load_json(STATE_FEEDS, {}) or {}
    feeds = state.get("feeds") or []
    feed_map = {f.get("id"): f for f in feeds if isinstance(f, dict) and f.get("id")}
    ok = [f for f in feeds if isinstance(f, dict) and f.get("ok") and f.get("spider_key")]
    ok.sort(key=lambda f: (-int(f.get("priority", 0)), str(f.get("id"))))
    active = ok[0]["spider_key"] if ok else None
    return active, feed_map


def candidates_of(mod: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    if isinstance(mod.get("primary"), dict):
        out.append(mod["primary"])
    for c in mod.get("fallbacks") or []:
        if isinstance(c, dict):
            out.append(c)
    return out


def probe_ext_url(url: str, timeout: float) -> Dict[str, Any]:
    if not url:
        return {"ok": True, "status": 0, "elapsed_ms": 0, "error": None, "cached": False}
    with _URL_CACHE_LOCK:
        if url in _URL_CACHE:
            return dict(_URL_CACHE[url], cached=True)
    r = http_request(
        url,
        timeout=timeout,
        headers={"Range": "bytes=0-2047"},
        max_bytes=2048,
    )
    out = {
        "ok": bool(r["ok"]),
        "status": r["status"],
        "elapsed_ms": r["elapsed_ms"],
        "error": r["error"],
        "cached": False,
    }
    with _URL_CACHE_LOCK:
        _URL_CACHE[url] = out
    return out


def extract_first_play_url(item: Dict[str, Any]) -> Optional[str]:
    raw = item.get("vod_play_url")
    if not isinstance(raw, str) or not raw:
        return None
    for group in raw.split("$$$"):
        for entry in group.split("#"):
            if "$" in entry:
                _, _, link = entry.rpartition("$")
            else:
                link = entry
            link = link.strip()
            if link.startswith(("http://", "https://")):
                return link
    return None


def speed_probe(url: str, timeout: float = 6.0) -> Tuple[float, str, bool]:
    """Fetch the first 256 KiB of a stream and return (Mbps, note, is_direct)."""
    t0 = time.monotonic()
    r = http_request(
        url,
        timeout=timeout,
        headers={"Range": "bytes=0-262143"},
        max_bytes=256 * 1024,
    )
    secs = max(time.monotonic() - t0, 0.001)
    body = r.get("body") or b""
    ct = str((r.get("headers") or {}).get("Content-Type") or "").lower()
    path = url.lower().split("?", 1)[0]
    is_direct = bool(
        "mpegurl" in ct
        or "video/" in ct
        or path.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts"))
        or body[:7] == b"#EXTM3U"
    )
    if not r["ok"]:
        return 0.0, f"speed_probe failed: status={r['status']} err={r['error']}", is_direct
    if body[:7] == b"#EXTM3U":
        return 0.0, "HLS playlist direct", True
    if len(body) < 16 * 1024 or not is_direct:
        return 0.0, f"not direct video: status={r['status']} ct={ct[:40]} bytes={len(body)}", is_direct
    mbps = (len(body) * 8.0) / 1_000_000.0 / secs
    return round(mbps, 2), f"sampled {len(body)}B in {int(secs * 1000)}ms", True


def maccms_query(base: str, params: Dict[str, Any], timeout: float) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    url = merge_url_params(base, params)
    data, meta = fetch_json(url, timeout=timeout)
    if not isinstance(data, dict):
        return None, {"url": url, **meta, "error": meta.get("error") or "not a JSON object"}
    return data, {"url": url, **meta}


def test_maccms(probe: Dict[str, Any], timeout: float, settings: Dict[str, Any]) -> Dict[str, Any]:
    bases = []
    for b in [probe.get("base_url")] + list(probe.get("mirrors") or []):
        if isinstance(b, str) and b.startswith(("http://", "https://")) and b not in bases:
            bases.append(b)
    if not bases:
        return {"ok": False, "error": "no base_url"}

    keyword = str(probe.get("keyword") or settings.get("default_keyword") or "斗罗")
    keywords = [keyword]
    for alt in ("电影", "爱情"):
        if alt not in keywords:
            keywords.append(alt)

    last_err = ""
    best_fail: Optional[Dict[str, Any]] = None
    for base in bases:
        for kw in keywords:
            attempts = [
                {"ac": "detail", "wd": kw, "pg": "1"},
                {"ac": "videolist", "wd": kw, "pg": "1"},
            ]
            for params in attempts:
                data, meta = maccms_query(base, params, timeout)
                if not data:
                    last_err = meta.get("error") or "request failed"
                    continue
                items = data.get("list")
                if not isinstance(items, list) or not items:
                    last_err = "empty list"
                    continue
                items = [x for x in items if isinstance(x, dict)]
                if not items:
                    last_err = "list has no objects"
                    continue
                latency_ms = int(meta.get("elapsed_ms") or 0)
                speed_mbps = 0.0
                speed_note = "not tested"
                direct_play = False
                play_url = None
                for item in items[:5]:
                    play_url = extract_first_play_url(item)
                    if play_url:
                        break
                if probe.get("speed_test", True) and play_url:
                    speed_mbps, speed_note, direct_play = speed_probe(play_url, timeout=min(6.0, timeout))
                elif play_url:
                    # Even when speed testing is off, classify HTML player pages vs direct streams.
                    _, speed_note, direct_play = speed_probe(play_url, timeout=min(6.0, timeout))
                require_speed = bool(probe.get("require_speed", settings.get("require_speed", False)))
                min_speed = float(settings.get("min_speed_mbps", 0.5))
                if require_speed and speed_mbps < min_speed:
                    best_fail = {
                        "ok": False,
                        "error": f"speed {speed_mbps} < {min_speed}",
                        "latency_ms": latency_ms,
                        "speed_mbps": speed_mbps,
                    }
                    last_err = best_fail["error"]
                    continue
                if speed_mbps > 0:
                    score = 1500.0 + min(speed_mbps, 40.0) * 60.0 - min(latency_ms, 4000) * 0.30
                else:
                    score = 1200.0 - min(latency_ms, 5000) * 0.20
                return {
                    "ok": True,
                    "active_base": base,
                    "latency_ms": latency_ms,
                    "speed_mbps": speed_mbps,
                    "speed_note": speed_note,
                    "score": round(score, 2),
                    "sample": str(items[0].get("vod_name") or "")[:80],
                    "play_url": bool(play_url),
                    "direct_play": bool(direct_play),
                    "error": None,
                }
    return {
        "ok": False,
        "error": last_err or "all attempts failed",
        "latency_ms": (best_fail or {}).get("latency_ms"),
        "speed_mbps": (best_fail or {}).get("speed_mbps"),
    }


def test_http(probe: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    url = probe.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "no http url"}
    r = http_request(url, timeout=timeout, max_bytes=65536)
    return {
        "ok": bool(r["ok"]),
        "active_base": None,
        "latency_ms": r["elapsed_ms"],
        "speed_mbps": 0.0,
        "score": round(800.0 - min(r["elapsed_ms"], 5000) * 0.1, 2),
        "error": r["error"],
    }


def probe_candidate(cand: Dict[str, Any], timeout: float, settings: Dict[str, Any]) -> Dict[str, Any]:
    probe = cand.get("probe") or {}
    ptype = probe.get("type")
    if ptype == "maccms":
        return test_maccms(probe, timeout, settings)
    if ptype == "http":
        return test_http(probe, timeout)
    if ptype == "local":
        # A local Python spider is only healthy if it compiles and exposes
        # the Spider entry points; file existence alone hid broken sources.
        rel = str(probe.get("path") or "").lstrip("/")
        p = ROOT / rel if rel else None
        ok = bool(p and p.is_file() and p.stat().st_size > 0)
        error = None if ok else f"local file missing: {rel}"
        if ok and p.suffix == ".py":
            try:
                import ast

                tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
                spider = next(
                    (n for n in tree.body
                     if isinstance(n, ast.ClassDef) and n.name == "Spider"),
                    None,
                )
                methods = {
                    n.name for n in (spider.body if spider else [])
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                required = {"init", "homeContent", "categoryContent",
                            "detailContent", "playerContent", "searchContent"}
                missing = sorted(required - methods)
                if spider is None or missing:
                    ok = False
                    error = f"local spider missing entry points: {missing or ['Spider']}"
            except Exception as exc:
                ok = False
                error = f"local spider compile failed: {exc}"
        return {
            "ok": ok,
            "latency_ms": 0,
            "speed_mbps": 0.0,
            "score": 800.0 if ok else 0.0,
            "error": error,
        }
    if ptype == "spider":
        ext_url = probe.get("ext_url")
        if ext_url:
            r = probe_ext_url(ext_url, min(timeout, 6.0))
            return {
                "ok": bool(r["ok"]),
                "optional_ok": bool(r["ok"]),
                "latency_ms": r["elapsed_ms"],
                "speed_mbps": 0.0,
                "score": 900.0 - min(r["elapsed_ms"], 5000) * 0.08,
                "error": r["error"],
            }
        return {"ok": True, "optional_ok": True, "latency_ms": 0, "speed_mbps": 0.0, "score": 900.0, "error": None}
    return {"ok": False, "error": f"unknown probe type {ptype}"}


def check_module(mod: Dict[str, Any], active_spider: Optional[str], feed_map: Dict[str, Any], timeout: float, settings: Dict[str, Any]) -> Dict[str, Any]:
    now = now_iso()
    if not mod.get("enabled", True):
        return {"status": "disabled", "checked_at": now, "error": "disabled"}
    cands = candidates_of(mod)
    if not cands:
        return {"status": "failed", "checked_at": now, "error": "no candidates"}

    stype = mod.get("type")
    # Standalone Python/JS modules run directly from their own api file and do
    # not depend on the active feed's spider jar profile.
    standalone = bool(mod.get("standalone"))
    if stype == 3 and active_spider and not standalone:
        # Only the spider profile matching the active feed can be used by TVBox.
        eligible = [c for c in cands if c.get("spider_key") == active_spider]
        if not eligible:
            return {
                "status": "standby",
                "checked_at": now,
                "error": "spider profile not active",
                "selected_index": None,
            }
    else:
        eligible = cands

    last_error = ""
    for idx, cand in enumerate(cands):
        if cand not in eligible:
            continue
        feed = feed_map.get(cand.get("feed_id"), {})
        if stype == 3 and not standalone:
            if not feed or not feed.get("ok"):
                last_error = f"feed {cand.get('feed_id')} not ok"
                continue
        res = probe_candidate(cand, timeout, settings)
        if res.get("ok"):
            if stype == 3:
                res["score"] = round(900.0 + int(cand.get("feed_priority", 0)) * 3 - min(res.get("latency_ms") or 0, 4000) * 0.05, 2)
            return {
                "status": "ok",
                "checked_at": now,
                "selected_index": idx,
                "selected_feed_id": cand.get("feed_id"),
                "active_base": res.get("active_base"),
                "latency_ms": res.get("latency_ms"),
                "speed_mbps": res.get("speed_mbps"),
                "speed_note": res.get("speed_note"),
                "direct_play": bool(res.get("direct_play", False)),
                "score": res.get("score"),
                "sample": res.get("sample"),
                "healed": idx > 0,
                "error": None,
            }
        if stype == 3 and (cand.get("probe") or {}).get("optional", True):
            # Optional ext URL probe failed, but the feed itself is healthy.
            return {
                "status": "degraded",
                "checked_at": now,
                "selected_index": idx,
                "selected_feed_id": cand.get("feed_id"),
                "active_base": None,
                "latency_ms": res.get("latency_ms"),
                "speed_mbps": 0.0,
                "score": round(700.0 + int(cand.get("feed_priority", 0)) * 2, 2),
                "healed": idx > 0,
                "error": res.get("error"),
            }
        last_error = str(res.get("error") or "probe failed")

    return {
        "status": "failed",
        "checked_at": now,
        "selected_index": None,
        "active_base": None,
        "latency_ms": None,
        "speed_mbps": 0.0,
        "score": 0.0,
        "error": last_error[:300],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=float, default=None)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    settings = load_json(SETTINGS_FILE, {}) or {}
    timeout = float(args.timeout or settings.get("probe_timeout", 8))
    active_spider, feed_map = active_feed_info()
    modules = load_modules()
    if args.only:
        needle = args.only.lower()
        modules = {k: v for k, v in modules.items() if needle in k.lower() or needle in str(v.get("name", "")).lower()}

    results: Dict[str, Any] = {}
    started = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {
            ex.submit(check_module, mod, active_spider, feed_map, timeout, settings): mid
            for mid, mod in modules.items()
        }
        for fut in concurrent.futures.as_completed(futs):
            mid = futs[fut]
            try:
                results[mid] = fut.result()
            except Exception as e:
                results[mid] = {
                    "status": "failed",
                    "checked_at": now_iso(),
                    "error": f"{type(e).__name__}: {e}"[:300],
                }

    counts: Dict[str, int] = {}
    for r in results.values():
        st = r.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1

    out = {
        "generated_at": now_iso(),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "active_spider_key": active_spider,
        "counts": counts,
        "modules": dict(sorted(results.items())),
    }
    save_json(HEALTH_FILE, out)
    print(
        f"[check] active_spider={active_spider} modules={len(results)} "
        + " ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        + f" duration={out['duration_ms']}ms"
    )
    ok = [r for r in results.values() if r.get("status") == "ok"]
    if ok:
        ok.sort(key=lambda r: -float(r.get("score") or 0))
        print("  top healthy: " + ", ".join(f"{r.get('latency_ms', '?')}ms/{r.get('speed_mbps', 0)}Mbps" for r in ok[:5]))
    failed = [(mid, r) for mid, r in results.items() if r.get("status") == "failed"]
    for mid, r in failed[:8]:
        print(f"  failed {mid}: {r.get('error')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
