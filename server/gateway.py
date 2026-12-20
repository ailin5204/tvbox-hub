#!/usr/bin/env python3
"""Lightweight MacCMS-compatible aggregation gateway for TVBox.

It only aggregates metadata (search/list/detail) across healthy type-1 sources
and never proxies video streams. Video CDN traffic stays between TVBox and the
upstream CDN.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys_path = str(ROOT / "scripts")
import sys

if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from common import (  # noqa: E402
    b64url_decode,
    b64url_encode,
    fetch_json,
    load_json,
    merge_url_params,
)

UPSTREAMS_FILE = ROOT / "state" / "upstreams.json"
DIST_DIR = ROOT / "dist"
SPIDER_DIR = ROOT / "assets" / "spiders"
CACHE_TTL_SEARCH = 180.0
CACHE_TTL_DETAIL = 600.0


class TTLCache:
    def __init__(self, max_items: int = 600):
        self._data: Dict[str, Tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self._max = max_items

    def get(self, key: str) -> Any:
        now = time.time()
        with self._lock:
            hit = self._data.get(key)
            if not hit:
                return None
            if hit[0] < now:
                self._data.pop(key, None)
                return None
            return hit[1]

    def set(self, key: str, value: Any, ttl: float) -> None:
        with self._lock:
            if len(self._data) >= self._max:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.time() + ttl, value)


_CACHE = TTLCache()
_UPSTREAMS_LOCK = threading.Lock()
_UPSTREAMS_STATE: Dict[str, Any] = {"mtime": None, "items": []}


def load_upstreams() -> List[Dict[str, Any]]:
    try:
        mtime = UPSTREAMS_FILE.stat().st_mtime
    except OSError:
        return []
    with _UPSTREAMS_LOCK:
        if _UPSTREAMS_STATE["mtime"] == mtime:
            return list(_UPSTREAMS_STATE["items"])
        data = load_json(UPSTREAMS_FILE, {}) or {}
        items = [u for u in data.get("upstreams") or [] if isinstance(u, dict) and u.get("api")]
        items.sort(key=lambda u: (-float(u.get("score") or 0), u.get("latency_ms") or 99999))
        _UPSTREAMS_STATE["mtime"] = mtime
        _UPSTREAMS_STATE["items"] = items
        return list(items)


def encode_id(site_key: str, vod_id: Any) -> str:
    return "s." + b64url_encode(site_key) + "." + b64url_encode(str(vod_id))


def decode_id(token: str) -> Optional[Tuple[str, str]]:
    if not isinstance(token, str) or not token.startswith("s."):
        return None
    parts = token.split(".", 2)
    if len(parts) != 3:
        return None
    try:
        return b64url_decode(parts[1]), b64url_decode(parts[2])
    except Exception:
        return None


def normalize_item(item: Any, up: Dict[str, Any], detail: bool = False) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    vid = item.get("vod_id")
    if vid is None or str(vid).strip() == "":
        return None
    out = dict(item)
    out["vod_id"] = encode_id(str(up.get("key") or up.get("id") or ""), vid)
    out.setdefault("vod_name", "")
    out.setdefault("vod_pic", item.get("vod_pic_thumb") or "")
    out.setdefault("vod_remarks", "")
    out.setdefault("vod_year", "")
    out.setdefault("type_name", "")
    if detail:
        out.setdefault("vod_play_from", "")
        out.setdefault("vod_play_url", "")
        return out
    # Keep list/search responses small and fast: TVBox only needs summary fields.
    keep = (
        "vod_id",
        "vod_name",
        "vod_pic",
        "vod_pic_thumb",
        "vod_remarks",
        "vod_year",
        "vod_area",
        "vod_lang",
        "type_name",
        "type_id",
    )
    small = {k: out.get(k) for k in keep if k in out and out.get(k) is not None}
    small.setdefault("vod_remarks", "")
    small.setdefault("vod_year", "")
    small.setdefault("type_name", "")
    return small


def _json_list(data: Any) -> List[Dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    items = data.get("list")
    if not isinstance(items, list):
        return []
    return [x for x in items if isinstance(x, dict)]


def query_upstream(
    up: Dict[str, Any],
    *,
    wd: str = "",
    ids: str = "",
    pg: int = 1,
    timeout: float = 3.5,
) -> Dict[str, Any]:
    base = str(up.get("api") or "")
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "items": [], "elapsed_ms": 0, "error": "bad api url"}

    attempts: List[Dict[str, Any]]
    if ids:
        attempts = [
            {"ac": "detail", "ids": ids},
            {"ac": "videolist", "ids": ids},
        ]
    else:
        attempts = [
            {"ac": "videolist", "pg": str(pg)},
            {"ac": "detail", "pg": str(pg)},
        ]
        if wd:
            for a in attempts:
                a["wd"] = wd

    last_err = ""
    started = time.time()
    for params in attempts:
        url = merge_url_params(base, params)
        data, meta = fetch_json(url, timeout=timeout)
        if not isinstance(data, dict):
            last_err = str(meta.get("error") or "bad json")
            continue
        items = _json_list(data)
        elapsed = int(meta.get("elapsed_ms") or ((time.time() - started) * 1000))
        if items:
            return {"ok": True, "items": items, "elapsed_ms": elapsed, "error": None}
        last_err = "empty list"
    return {
        "ok": False,
        "items": [],
        "elapsed_ms": int((time.time() - started) * 1000),
        "error": last_err or "no results",
    }


def aggregate_list(wd: str, pg: int) -> List[Dict[str, Any]]:
    upstreams = load_upstreams()
    if not upstreams:
        return []
    collected: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    max_workers = min(8, len(upstreams))
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
    futs = {}
    for idx, up in enumerate(upstreams):
        futs[ex.submit(query_upstream, up, wd=wd, pg=pg, timeout=2.0)] = (idx, up)
    try:
        for fut in concurrent.futures.as_completed(futs, timeout=2.2):
            idx, up = futs[fut]
            try:
                res = fut.result()
            except Exception as e:
                res = {"ok": False, "items": [], "error": str(e)}
            if res.get("ok") and res.get("items"):
                collected.append((idx, up, res))
    except concurrent.futures.TimeoutError:
        pass
    finally:
        # Do not wait for slow upstreams after the latency budget expires.
        ex.shutdown(wait=False, cancel_futures=True)
    collected.sort(key=lambda x: x[0])

    merged: List[Dict[str, Any]] = []
    seen = set()
    limit = 30
    for idx, up, res in collected:
        for raw in res["items"]:
            item = normalize_item(raw, up)
            if not item:
                continue
            name = str(item.get("vod_name") or "").strip().lower()
            year = str(item.get("vod_year") or "").strip()
            dedupe = (name, year) if name else None
            if dedupe and dedupe in seen:
                continue
            if dedupe:
                seen.add(dedupe)
            merged.append(item)
            if len(merged) >= limit:
                return merged
    return merged


def aggregate_detail(ids_param: str) -> List[Dict[str, Any]]:
    upstreams = load_upstreams()
    if not upstreams:
        return []
    by_key: Dict[str, List[str]] = {}
    raw_ids: List[str] = []
    for token in [t.strip() for t in ids_param.split(",") if t.strip()]:
        dec = decode_id(token)
        if dec:
            by_key.setdefault(dec[0], []).append(dec[1])
        else:
            raw_ids.append(token)

    up_by_key = {}
    for up in upstreams:
        up_by_key[str(up.get("key") or up.get("id") or "")] = up
        up_by_key[str(up.get("id") or "")] = up

    jobs: List[Tuple[Dict[str, Any], str]] = []
    for key, id_list in by_key.items():
        up = up_by_key.get(key)
        if up:
            jobs.append((up, ",".join(id_list)))
    if raw_ids:
        for up in upstreams[:6]:
            jobs.append((up, ",".join(raw_ids)))

    if not jobs:
        return []
    results: List[Tuple[int, Dict[str, Any], List[Dict[str, Any]]]] = []
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(jobs)))
    futs = {ex.submit(query_upstream, up, ids=ids, timeout=4.0): (idx, up) for idx, (up, ids) in enumerate(jobs)}
    try:
        for fut in concurrent.futures.as_completed(futs, timeout=5.5):
            idx, up = futs[fut]
            try:
                res = fut.result()
            except Exception:
                res = {"ok": False, "items": []}
            if res.get("ok") and res.get("items"):
                results.append((idx, up, res["items"]))
    except concurrent.futures.TimeoutError:
        pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda x: x[0])
    out: List[Dict[str, Any]] = []
    seen = set()
    for idx, up, items in results:
        for raw in items:
            item = normalize_item(raw, up, detail=True)
            if not item:
                continue
            vid = item.get("vod_id")
            if vid in seen:
                continue
            seen.add(vid)
            out.append(item)
    return out


def mac_response(items: List[Dict[str, Any]], page: int = 1) -> Dict[str, Any]:
    return {
        "code": 1,
        "msg": "数据列表",
        "page": page,
        "pagecount": 1,
        "limit": str(len(items)),
        "total": len(items),
        "list": items,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "tvbox-hub-gateway/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[gateway] %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Cache-Control", "public, max-age=60")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj: Any, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_OPTIONS(self) -> None:
        self._send(204, b"", "text/plain")

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

        def q1(name: str, default: str = "") -> str:
            vals = qs.get(name)
            return vals[0] if vals else default

        if path == "/" or path == "/healthz":
            ups = load_upstreams()
            self._json(
                {
                    "ok": True,
                    "service": "tvbox-hub-gateway",
                    "upstreams": len(ups),
                    "feed": [u.get("name") for u in ups[:5]],
                    "time": int(time.time()),
                }
            )
            return

        if path in ("/tvbox.json", "/tvbox-lite.json"):
            name = path.lstrip("/")
            f = DIST_DIR / name
            if not f.exists():
                self._json({"code": 0, "msg": "config not built"}, 404)
                return
            self._send(200, f.read_bytes(), "application/json; charset=utf-8")
            return

        if path.startswith("/assets/spiders/"):
            name = os.path.basename(path)
            f = SPIDER_DIR / name
            if not f.exists():
                self._json({"code": 0, "msg": "not found"}, 404)
                return
            self._send(200, f.read_bytes(), "application/octet-stream")
            return

        if path.startswith("/api.php/provide/vod"):
            ac = q1("ac", "list").lower()
            wd = q1("wd")
            ids = q1("ids")
            try:
                pg = max(1, int(q1("pg", "1") or "1"))
            except ValueError:
                pg = 1
            cache_key = f"{ac}|{wd}|{ids}|{pg}"
            cached = _CACHE.get(cache_key)
            if cached is not None:
                self._json(cached)
                return
            if ids:
                items = aggregate_detail(ids)
                resp = mac_response(items, 1)
                _CACHE.set(cache_key, resp, CACHE_TTL_DETAIL)
            else:
                items = aggregate_list(wd, pg)
                resp = mac_response(items, pg)
                _CACHE.set(cache_key, resp, CACHE_TTL_SEARCH if wd else 60.0)
            self._json(resp)
            return

        self._json({"code": 0, "msg": "not found", "path": path}, 404)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("GATEWAY_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GATEWAY_PORT", "18140")))
    args = ap.parse_args()

    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[gateway] listening on http://{args.host}:{args.port} upstreams={len(load_upstreams())}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
