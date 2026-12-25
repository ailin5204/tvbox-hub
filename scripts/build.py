#!/usr/bin/env python3
"""Build TVBox JSON from healthy source modules with safety rollback."""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common import ROOT, http_request, load_json, now_iso, save_json

SETTINGS_FILE = ROOT / "config" / "settings.json"
BASE_FILE = ROOT / "config" / "base.json"
AUTO_FILE = ROOT / "sources" / "auto" / "sites.json"
MANUAL_DIR = ROOT / "sources" / "manual"
STATE_FEEDS = ROOT / "state" / "feeds.json"
HEALTH_FILE = ROOT / "state" / "health.json"
DIST_DIR = ROOT / "dist"
SNAPSHOT_DIR = ROOT / "state" / "snapshots"
UPSTREAMS_FILE = ROOT / "state" / "upstreams.json"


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
                if isinstance(mod, dict):
                    mod = dict(mod)
                    mid = str(mod.get("id") or p.stem)
                    mod["id"] = mid
                    mod["manual"] = True
                    modules[mid] = mod
    return modules


def parse_time(value: str) -> Optional[float]:
    if not value:
        return None
    try:
        s = value.replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def candidates_of(mod: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    if isinstance(mod.get("primary"), dict):
        out.append(mod["primary"])
    for c in mod.get("fallbacks") or []:
        if isinstance(c, dict):
            out.append(c)
    return out


def replace_placeholders(obj: Any, base: str) -> Any:
    if isinstance(obj, str):
        return obj.replace("{base}", base.rstrip("/"))
    if isinstance(obj, list):
        return [replace_placeholders(x, base) for x in obj]
    if isinstance(obj, dict):
        return {k: replace_placeholders(v, base) for k, v in obj.items()}
    return obj


def pick_active_feed() -> Optional[Dict[str, Any]]:
    state = load_json(STATE_FEEDS, {}) or {}
    feeds = [f for f in state.get("feeds") or [] if isinstance(f, dict) and f.get("ok") and f.get("spider_key")]
    feeds.sort(key=lambda f: (-int(f.get("priority", 0)), str(f.get("id"))))
    return feeds[0] if feeds else None


def choose_spider_value(feed: Optional[Dict[str, Any]], settings: Dict[str, Any]) -> Optional[str]:
    if not feed:
        return None
    repobase = str(settings.get("spider_base_url") or settings.get("repo_raw_base") or "").rstrip("/")
    md5 = feed.get("spider_md5")
    if repobase and md5:
        local = ROOT / "assets" / "spiders" / f"{md5}.jpg"
        if local.exists():
            return f"{repobase}/assets/spiders/{md5}.jpg;md5;{md5}"
    override = settings.get("spider_override_url")
    if override:
        if md5 and ";md5;" not in override:
            return f"{override};md5;{md5}"
        return override
    return feed.get("spider") or None


def select_modules(
    modules: Dict[str, Dict[str, Any]],
    health: Dict[str, Any],
    active_feed: Optional[Dict[str, Any]],
    settings: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    active_spider = active_feed.get("spider_key") if active_feed else None
    max_age = float(settings.get("max_age_seconds", 21600))
    min_speed = float(settings.get("min_speed_mbps", 0.5))
    now = time.time()

    selected: List[Dict[str, Any]] = []
    upstreams: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for mid, mod in modules.items():
        if not mod.get("enabled", True):
            skipped.append({"id": mid, "reason": "disabled"})
            continue
        h = (health.get("modules") or {}).get(mid)
        if not isinstance(h, dict):
            skipped.append({"id": mid, "reason": "no health record"})
            continue
        st = h.get("status")
        if st not in ("ok", "degraded"):
            skipped.append({"id": mid, "reason": f"health={st}"})
            continue
        checked = parse_time(str(h.get("checked_at") or ""))
        if checked is None or now - checked > max_age:
            skipped.append({"id": mid, "reason": "stale health"})
            continue
        cands = candidates_of(mod)
        idx = h.get("selected_index")
        if not isinstance(idx, int) or not (0 <= idx < len(cands)):
            skipped.append({"id": mid, "reason": "bad selected_index"})
            continue
        cand = cands[idx]
        stype = mod.get("type", cand.get("tvbox", {}).get("type"))

        # Spider sites must match the active feed's spider jar/profile, except
        # standalone Python/JS modules that carry their own runtime file.
        standalone = bool(mod.get("standalone"))
        if stype == 3 and active_spider and not standalone and cand.get("spider_key") != active_spider:
            skipped.append({"id": mid, "reason": "spider standby"})
            continue

        tvbox = copy.deepcopy(cand.get("tvbox") or {})
        if not isinstance(tvbox, dict) or not tvbox.get("key"):
            skipped.append({"id": mid, "reason": "missing tvbox key"})
            continue
        active_base = h.get("active_base")
        if stype == 1 and isinstance(active_base, str) and active_base.startswith(("http://", "https://")):
            tvbox["api"] = active_base
        elif active_base:
            tvbox = replace_placeholders(tvbox, active_base)
        else:
            tvbox = replace_placeholders(tvbox, "")

        if stype == 1:
            speed = float(h.get("speed_mbps") or 0.0)
            if speed > 0 and speed < min_speed:
                skipped.append({"id": mid, "reason": f"slow speed={speed}"})
                continue
            require_direct = bool(settings.get("require_direct_api", True))
            if require_direct and not bool(h.get("direct_play", False)):
                skipped.append({"id": mid, "reason": "non-direct play url (needs parser)"})
                continue

        entry = {
            "id": mid,
            "name": str(mod.get("name") or tvbox.get("name") or tvbox.get("key")),
            "type": stype,
            "tvbox": tvbox,
            "score": float(h.get("score") or 0.0),
            "latency_ms": h.get("latency_ms"),
            "speed_mbps": float(h.get("speed_mbps") or 0.0),
            "priority": int(mod.get("priority", 0)),
            "order": int(mod.get("order", 9999)),
            "role": mod.get("role", "fallback"),
            "manual": bool(mod.get("manual")),
            "healed": bool(h.get("healed")),
            "feed_id": cand.get("feed_id"),
            "active_base": active_base,
            "python": bool(mod.get("python") or mod.get("runtime") == "python"),
        }
        selected.append(entry)
        if stype == 1 and st == "ok":
            upstreams.append(
                {
                    "id": mid,
                    "key": tvbox.get("key"),
                    "name": entry["name"],
                    "api": tvbox.get("api"),
                    "score": entry["score"],
                    "latency_ms": entry["latency_ms"],
                    "speed_mbps": entry["speed_mbps"],
                    "priority": entry["priority"],
                }
            )

    manual = [e for e in selected if e["manual"]]
    api = [e for e in selected if not e["manual"] and e["type"] == 1]
    spider = [e for e in selected if not e["manual"] and e["type"] != 1]
    manual.sort(key=lambda e: (-e["priority"], -e["score"], e["order"]))
    api.sort(key=lambda e: (-e["priority"], -e["score"], e["order"]))
    # Keep the active feed's original ordering for spider sites.
    feed_rank = {}
    try:
        state = load_json(STATE_FEEDS, {}) or {}
        for f in state.get("feeds") or []:
            feed_rank[f.get("id")] = -int(f.get("priority", 0))
    except Exception:
        pass
    # Premium first: 4K/原盘/Emby/蓝光 sites lead, then faster/healthier
    # entries; slow or ordinary sites fall off the published cap.
    premium = re.compile(r"4K|原盘|Emby|蓝光|HDR|杜比|UHD|超清", re.I)
    spider.sort(key=lambda e: (
        0 if premium.search(str(e["name"])) else 1,
        feed_rank.get(e["feed_id"], 0),
        -e["score"],
        e["latency_ms"] if isinstance(e["latency_ms"], (int, float)) and e["latency_ms"] else 99999,
        e["order"],
    ))
    upstreams.sort(key=lambda u: (-float(u.get("score") or 0), u.get("latency_ms") or 99999))
    return manual + api + spider, upstreams, skipped


def make_site_list(entries: List[Dict[str, Any]], settings: Dict[str, Any], lite: bool = False) -> List[Dict[str, Any]]:
    if not lite:
        limit = int(settings.get("max_sites", 150))
        max_api = int(settings.get("max_api_sites", 20))
        chosen = []
        api_count = 0
        for e in entries:
            if e["type"] == 1 and not e["manual"] and api_count >= max_api:
                continue
            if e["type"] == 1 and not e["manual"]:
                api_count += 1
            chosen.append(e)
            if len(chosen) >= limit:
                break
    else:
        limit = int(settings.get("lite_sites", 20))
        manual = [e for e in entries if e["manual"]]
        api = [e for e in entries if not e["manual"] and e["type"] == 1]
        spider = [e for e in entries if not e["manual"] and e["type"] != 1]
        chosen = manual + api[: max(4, limit // 3)] + spider
        chosen = chosen[:limit]

    sites = []
    used_keys = set()
    used_names = set()
    for e in chosen:
        tv = dict(e["tvbox"])
        key = str(tv.get("key") or e["id"])
        if key in used_keys:
            key = f"{key}_{len(sites) + 1}"
        used_keys.add(key)
        tv["key"] = key
        name = str(tv.get("name") or e["name"])
        tv["name"] = name
        used_names.add(name)
        # Strip internal placeholders if any
        sites.append(tv)
    return sites


def validate_config(cfg: Dict[str, Any], min_sites: int) -> List[str]:
    errs = []
    if not isinstance(cfg, dict):
        return ["config is not an object"]
    sites = cfg.get("sites")
    if not isinstance(sites, list):
        errs.append("sites is not a list")
    else:
        if len(sites) < min_sites:
            errs.append(f"too few sites: {len(sites)} < {min_sites}")
        keys = [s.get("key") for s in sites if isinstance(s, dict)]
        if len(keys) != len(set(keys)):
            errs.append("duplicate site keys")
        if any(not isinstance(s, dict) for s in sites):
            errs.append("non-object site")
    for k in ("parses", "lives", "rules"):
        if k in cfg and not isinstance(cfg[k], list):
            errs.append(f"{k} is not a list")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-shrink", action="store_true")
    ap.add_argument("--lite-sites", type=int, default=None)
    args = ap.parse_args()

    settings = load_json(SETTINGS_FILE, {}) or {}
    if args.lite_sites is not None:
        settings["lite_sites"] = args.lite_sites
    base = load_json(BASE_FILE, {}) or {}
    health = load_json(HEALTH_FILE, {}) or {}
    active_feed = pick_active_feed()
    modules = load_modules()

    entries, upstreams, skipped = select_modules(modules, health, active_feed, settings)
    exclude_direct = bool(settings.get("exclude_direct_apis", False))
    direct_compat_sites = [
        copy.deepcopy(e["tvbox"])
        for e in entries
        if e.get("type") == 1 and isinstance(e.get("tvbox"), dict)
    ]
    if exclude_direct:
        # User preference: publish only spider/Python sources, never direct
        # MacCMS/XML API sites. Keep them only for the compatibility variants
        # that cannot run Java/Python spiders.
        entries = [e for e in entries if e.get("type") not in (0, 1)]
    python_entries = [e for e in entries if e.get("python")]
    regular_entries = [e for e in entries if not e.get("python")]
    python_keys = {
        str((e.get("tvbox") or {}).get("key") or e.get("id"))
        for e in python_entries
    }
    site_limit_max = int(settings.get("max_sites", 150))
    entries_total = len(entries)

    # Base config fields, then override volatile metadata from the active feed.
    cfg: Dict[str, Any] = copy.deepcopy(base)
    config_name = str(settings.get("config_name") or "").strip()
    if config_name:
        cfg["name"] = config_name
        cfg["title"] = config_name
        cfg["warningText"] = config_name
    cfg.pop("sites", None)
    cfg.setdefault("spider", "")
    cfg.setdefault("parses", [])
    cfg.setdefault("lives", [])
    cfg.setdefault("rules", [])
    cfg.setdefault("ads", [])
    cfg.setdefault("doh", [])
    cfg.setdefault("headers", [])
    if active_feed:
        for k in ("wallpaper", "logo"):
            if active_feed.get(k):
                cfg[k] = active_feed[k]
        spider_value = choose_spider_value(active_feed, settings)
        if spider_value:
            cfg["spider"] = spider_value
        for k in ("parses", "lives", "rules", "ads", "doh", "headers"):
            if active_feed.get(k):
                cfg[k] = active_feed[k]

    site_entries = entries
    # Keep LITE broadly compatible: no standalone Python spiders there.
    lite_entries = regular_entries
    gateway = settings.get("gateway") or {}
    gateway_site = None
    if gateway.get("enabled", True) and gateway.get("public_url"):
        public = str(gateway["public_url"]).rstrip("/")
        # Retry once with a longer budget: a single slow TLS handshake must
        # not drop the aggregate site from every published config.
        gw_health = http_request(public + "/healthz", timeout=4, max_bytes=4096)
        if not gw_health.get("ok"):
            gw_health = http_request(public + "/healthz", timeout=10, max_bytes=4096)
        gw_body = gw_health.get("body") or b""
        if not (
            gw_health.get("ok")
            and (b"tvbox-hub-gateway" in gw_body or b"linlin-tvbox-gateway" in gw_body)
        ):
            print(f"[build] gateway health check failed, skipping {public}: {gw_health.get('error')}")
            gateway = {}
    if gateway.get("enabled", True) and gateway.get("public_url"):
        public = str(gateway["public_url"]).rstrip("/")
        gateway_site = {
            "key": str(gateway.get("site_key") or "dsh_gateway"),
            "name": str(gateway.get("site_name") or "DSH 聚合"),
            "type": 1,
            "api": f"{public}/api.php/provide/vod/",
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        }
        site_entries = [{"tvbox": gateway_site, "type": 1, "manual": True, "id": "gateway", "priority": 9999, "score": 9999, "order": -1}] + entries
        # Lite stays Python-free for broad compatibility; gateway + regular only.
        lite_entries = [{"tvbox": gateway_site, "type": 1, "manual": True, "id": "gateway", "priority": 9999, "score": 9999, "order": -1}] + regular_entries

    cfg["sites"] = make_site_list(site_entries, settings, lite=False)
    lite_cfg = copy.deepcopy(cfg)
    lite_cfg["sites"] = make_site_list(lite_entries, settings, lite=True)

    # iOS / CMS-only config: keep only standard MacCMS (type=1) sites so apps
    # that cannot run Android Java spider jars still work.
    ios_cfg: Dict[str, Any] = {
        "name": cfg.get("name", ""),
        "title": cfg.get("title", ""),
        "warningText": cfg.get("warningText", ""),
        "sites": (
            copy.deepcopy(direct_compat_sites)
            if exclude_direct
            else [copy.deepcopy(s) for s in cfg["sites"] if s.get("type") == 1]
        ),
        "parses": copy.deepcopy(cfg.get("parses", [])),
        "lives": copy.deepcopy(cfg.get("lives", [])),
        "rules": copy.deepcopy(cfg.get("rules", [])),
    }

    # 4K / premium oriented config: keep the gateway plus 4K/原盘/Emby/蓝光 spider sites.
    fourk_pattern = re.compile(r"4K|4k|原盘|Emby|蓝光|HDR|杜比|UHD|超清")
    gateway_key = str(gateway.get("site_key") or "dsh_gateway") if gateway else ""
    # Build the 4K list from every healthy selected entry, not only the
    # capped main list, and keep it tight (<=30) so it stays fast.
    fourk_sites = []
    seen_keys = set()
    if gateway_site:
        fourk_sites.append(copy.deepcopy(gateway_site))
        seen_keys.add(gateway_site.get("key"))
    for e in entries:
        s = e["tvbox"]
        name = str(s.get("name") or e["name"])
        if s.get("key") in python_keys or s.get("key") in seen_keys:
            continue
        if e.get("type") == 3 and fourk_pattern.search(name):
            fourk_sites.append(copy.deepcopy(s))
            seen_keys.add(s.get("key"))
        if len(fourk_sites) >= 30:
            break
    fourk_cfg: Dict[str, Any] = copy.deepcopy(cfg)
    fourk_cfg["sites"] = fourk_sites

    # TV compatibility config: drop 4K/HEVC-heavy sites that older TV decoders fail on.
    tv_sites = [
        copy.deepcopy(s)
        for s in cfg["sites"]
        if s.get("key") not in python_keys
        and not (s.get("type") == 3 and fourk_pattern.search(str(s.get("name") or "")))
    ]
    tv_cfg: Dict[str, Any] = copy.deepcopy(cfg)
    tv_cfg["sites"] = tv_sites
    tv_spider_base = str(settings.get("tv_spider_base_url") or "").rstrip("/")
    if tv_spider_base and active_feed and active_feed.get("spider_md5"):
        md5 = active_feed["spider_md5"]
        local_asset = ROOT / "assets" / "spiders" / f"{md5}.jpg"
        if local_asset.exists():
            tv_cfg["spider"] = f"{tv_spider_base}/assets/spiders/{md5}.jpg;md5;{md5}"

    # Ultra-compatible mobile config: only the fields present in classic TVBox JSON.
    mobile_cfg: Dict[str, Any] = {
        "sites": (
            copy.deepcopy(direct_compat_sites)
            if exclude_direct
            else [copy.deepcopy(s) for s in cfg["sites"] if s.get("type") == 1]
        ),
        "warningText": cfg.get("warningText", ""),
    }

    # Fast-start config: gateway + a few direct APIs + a few premium spider sites.
    fast_sites: List[Dict[str, Any]] = []
    if gateway_site:
        fast_sites.append(copy.deepcopy(gateway_site))
    fast_apis = [
        copy.deepcopy(s)
        for s in cfg["sites"]
        if s.get("type") == 1 and (not gateway_key or s.get("key") != gateway_key)
    ][:4]
    fast_spiders = [
        copy.deepcopy(s)
        for s in cfg["sites"]
        if s.get("key") not in python_keys
        and s.get("type") == 3
        and fourk_pattern.search(str(s.get("name") or ""))
    ][:10]
    if len(fast_spiders) < 6:
        existing_keys = {s.get("key") for s in fast_spiders}
        for s in cfg["sites"]:
            if s.get("type") == 3 and s.get("key") not in python_keys and s.get("key") not in existing_keys:
                fast_spiders.append(copy.deepcopy(s))
                existing_keys.add(s.get("key"))
            if len(fast_spiders) >= 10:
                break
    fast_cfg: Dict[str, Any] = copy.deepcopy(cfg)
    fast_cfg["sites"] = [copy.deepcopy(e["tvbox"]) for e in python_entries] + fast_sites + fast_apis + fast_spiders

    # Extreme speed config: a small set of fastest spider sites (plus the
    # standalone Python source when available), no direct APIs and no extra
    # metadata. The spider jar is required because all remaining sites use it.
    speed_sites: List[Dict[str, Any]] = [copy.deepcopy(e["tvbox"]) for e in python_entries]
    speed_sites += [
        copy.deepcopy(e["tvbox"])
        for e in regular_entries
        if e.get("type") == 3
    ][: max(0, 10 - len(speed_sites))]
    speed_cfg: Dict[str, Any] = {
        "spider": cfg.get("spider", ""),
        "sites": speed_sites,
        "warningText": cfg.get("warningText", ""),
    }

    repo_base = str(settings.get("repo_raw_base") or "").rstrip("/")
    multi_cfg: Dict[str, Any] = {
        "urls": [
            {"name": "琳琳自用·极速版", "url": f"{repo_base}/dist/tvbox-speed.json"},
            {"name": "琳琳自用·快速启动", "url": f"{repo_base}/dist/tvbox-fast.json"},
            {"name": "琳琳自用·标准", "url": f"{repo_base}/dist/tvbox.json"},
            {"name": "琳琳自用·4K精选", "url": f"{repo_base}/dist/tvbox-4k.json"},
        ]
    }

    # If there is a gateway entry, make sure it was not deduplicated out.
    if gateway_site and not any(s.get("key") == gateway_site["key"] for s in cfg["sites"]):
        cfg["sites"].insert(0, gateway_site)

    min_sites = int(settings.get("min_sites", 5))
    errs = validate_config(cfg, min_sites)
    if errs:
        print(f"[build] validation failed: {errs}", file=sys.stderr)
        save_json(
            ROOT / "state" / "last_build.json",
            {"ok": False, "built_at": now_iso(), "errors": errs, "sites": len(cfg.get("sites") or [])},
        )
        return 1

    prev_cfg = load_json(DIST_DIR / "tvbox.json", None)
    prev_count = len(prev_cfg.get("sites") or []) if isinstance(prev_cfg, dict) else 0
    ratio = float(settings.get("min_site_ratio", 0.5))
    if prev_count and len(cfg["sites"]) < max(min_sites, int(prev_count * ratio)) and not args.allow_shrink:
        msg = (
            f"refusing to shrink published config from {prev_count} to {len(cfg['sites'])} sites "
            f"(ratio<{ratio}); keeping previous dist/tvbox.json. Re-run with --allow-shrink to override."
        )
        print(f"[build] {msg}", file=sys.stderr)
        save_json(
            ROOT / "state" / "last_build.json",
            {
                "ok": False,
                "built_at": now_iso(),
                "errors": [msg],
                "previous_sites": prev_count,
                "candidate_sites": len(cfg["sites"]),
                "rolled_back": True,
            },
        )
        return 1

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    save_json(DIST_DIR / "tvbox.json", cfg)
    save_json(DIST_DIR / "tvbox-lite.json", lite_cfg)
    save_json(DIST_DIR / "tvbox-ios.json", ios_cfg)
    save_json(DIST_DIR / "tvbox-4k.json", fourk_cfg)
    save_json(DIST_DIR / "tvbox-tv.json", tv_cfg)
    save_json(DIST_DIR / "tvbox-mobile.json", mobile_cfg)
    save_json(DIST_DIR / "tvbox-fast.json", fast_cfg)
    save_json(DIST_DIR / "tvbox-speed.json", speed_cfg)
    save_json(DIST_DIR / "tvbox-multi.json", multi_cfg)
    # 琳琳私有源: auto-derived from main config, tidy order, no adult sites.
    import copy as _copy
    _priv = _copy.deepcopy(cfg)
    _priv["sites"] = [x for x in _priv["sites"]
                      if "51吃瓜" not in x.get("name", "")
                      and "半糖" not in x.get("name", "")
                      and "黄人" not in x.get("name", "")
                      and "追剧┃秒播" not in x.get("name", "")
                      and "蜡笔" not in x.get("name", "")
                      and "小枫" not in x.get("name", "")]
    for x in _priv["sites"]:
        if not x["name"].startswith("琳琳"):
            x["name"] = "琳琳私有·" + x["name"]
    def _rank(x):
        n = x.get("name", "")
        if "体育" in n:
            return 3
        if "网盘" in n or "云盘" in n:
            return 2
        if "咕噜" in n:
            return 0
        if "秒播" in n:
            return 1
        return 0
    _priv["sites"] = sorted(_priv["sites"], key=_rank)
    save_json(DIST_DIR / "private.json", _priv)
    save_json(UPSTREAMS_FILE, {"generated_at": now_iso(), "upstreams": upstreams})

    # Health summary for the public dist folder.
    h_mods = health.get("modules") or {}
    pub_health = {
        "generated_at": now_iso(),
        "active_feed": {
            "id": active_feed.get("id") if active_feed else None,
            "name": active_feed.get("name") if active_feed else None,
            "priority": active_feed.get("priority") if active_feed else None,
            "spider_md5": active_feed.get("spider_md5") if active_feed else None,
        },
        "counts": health.get("counts") or {},
        "published": {
            "full_sites": len(cfg["sites"]),
            "lite_sites": len(lite_cfg["sites"]),
            "ios_sites": len(ios_cfg["sites"]),
            "fourk_sites": len(fourk_cfg["sites"]),
            "tv_sites": len(tv_cfg["sites"]),
            "mobile_sites": len(mobile_cfg["sites"]),
            "fast_sites": len(fast_cfg["sites"]),
            "speed_sites": len(speed_cfg["sites"]),
            "upstreams": len(upstreams),
            "healed": sum(1 for e in entries if e["healed"]),
        },
        "modules": {
            mid: {
                "status": h.get("status"),
                "score": h.get("score"),
                "latency_ms": h.get("latency_ms"),
                "speed_mbps": h.get("speed_mbps"),
                "healed": h.get("healed", False),
                "selected_feed_id": h.get("selected_feed_id"),
                "checked_at": h.get("checked_at"),
                "error": h.get("error"),
            }
            for mid, h in h_mods.items()
            if isinstance(h, dict)
        },
    }
    save_json(DIST_DIR / "health.json", pub_health)

    lines = [
        "# TVBox Hub Build Report",
        "",
        f"- generated_at: {now_iso()}",
        f"- active_feed: {active_feed.get('name') if active_feed else 'none'} (`{active_feed.get('id') if active_feed else '-'}`)",
        f"- spider: `{cfg.get('spider')}`",
        f"- published sites: **{len(cfg['sites'])}** (lite: {len(lite_cfg['sites'])}, speed: {len(speed_cfg['sites'])})",
        f"- healthy API upstreams: **{len(upstreams)}**",
        f"- healed modules: **{pub_health['published']['healed']}**",
        f"- total known modules: {len(modules)}",
        f"- skipped/unhealthy: {len(skipped)}",
        "",
        "## Fastest API sources",
        "",
        "| site | latency | speed | score |",
        "|---|---:|---:|---:|",
    ]
    for u in upstreams[:15]:
        lines.append(
            f"| {u['name']} | {u.get('latency_ms', '-')} ms | {u.get('speed_mbps', 0)} MB/s | {u.get('score', 0)} |"
        )
    lines += [
        "",
        "## Failed / skipped (first 30)",
        "",
    ]
    for s in skipped[:30]:
        lines.append(f"- `{s['id']}`: {s['reason']}")
    (DIST_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    snap_dir = SNAPSHOT_DIR
    snap_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    save_json(snap_dir / f"tvbox-{stamp}.json", cfg)
    snaps = sorted(snap_dir.glob("tvbox-*.json"))
    for old in snaps[:-48]:
        try:
            old.unlink()
        except OSError:
            pass

    save_json(
        ROOT / "state" / "last_build.json",
        {
            "ok": True,
            "built_at": now_iso(),
            "active_feed": active_feed.get("id") if active_feed else None,
            "sites": len(cfg["sites"]),
            "lite_sites": len(lite_cfg["sites"]),
            "ios_sites": len(ios_cfg["sites"]),
            "fourk_sites": len(fourk_cfg["sites"]),
            "tv_sites": len(tv_cfg["sites"]),
            "mobile_sites": len(mobile_cfg["sites"]),
            "fast_sites": len(fast_cfg["sites"]),
            "speed_sites": len(speed_cfg["sites"]),
            "upstreams": len(upstreams),
            "known_modules": len(modules),
            "selected_modules": entries_total,
            "healed": pub_health["published"]["healed"],
            "spider": cfg.get("spider"),
        },
    )
    print(
        f"[build] ok active_feed={active_feed.get('id') if active_feed else None} "
        f"sites={len(cfg['sites'])} lite={len(lite_cfg['sites'])} "
        f"upstreams={len(upstreams)} healed={pub_health['published']['healed']} "
        f"skipped={len(skipped)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
