#!/usr/bin/env python3
"""影视库: scan library/py/*.py, validate Spider entries, generate configs.

Drop a TVBox Python spider into library/py/ (optional sidecar
library/py/<name>.json with {"name","key","ext","enabled","priority",
"searchable","quickSearch","filterable"}), run this script, commit & push.
It writes:
  sources/manual/library.json  -> picked up by check.py/build.py pipeline
  dist/library.json            -> standalone TVBox config for the library
  library/README.md            -> index of library sources
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB_PY = ROOT / "library" / "py"
CDN_BASE = "https://gh-proxy.com/https://raw.githubusercontent.com/ailin5204/tvbox-hub/main"
REQUIRED = ["init", "homeContent", "categoryContent", "detailContent",
            "playerContent", "searchContent"]


def spider_name(tree: ast.AST, fallback: str) -> str:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "getName":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Return):
                    if isinstance(sub.value, ast.Constant) and isinstance(sub.value.value, str) and sub.value.value.strip():
                        return sub.value.value.strip()
                    if isinstance(sub.value, ast.Name):
                        for n in tree.body:
                            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == sub.value.id for t in n.targets) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                                return n.value.value.strip()
    return fallback


def validate(path: Path) -> tuple[bool, str, str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError as e:
        return False, "", f"syntax error: {e}"
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Spider"), None)
    if cls is None:
        return False, "", "no Spider class"
    methods = {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    missing = [m for m in REQUIRED if m not in methods]
    if missing:
        return False, "", "missing: " + ",".join(missing)
    return True, spider_name(tree, path.stem), "ok"


def main() -> int:
    LIB_PY.mkdir(parents=True, exist_ok=True)
    modules, sites, rows, bad = [], [], [], []
    for py in sorted(LIB_PY.glob("*.py")):
        meta = {}
        sidecar = py.with_suffix(".json")
        if sidecar.exists():
            meta = json.loads(sidecar.read_text(encoding="utf-8"))
        ok, name, why = validate(py)
        name = meta.get("name") or name or py.stem
        key = meta.get("key") or "lib_" + re.sub(r"[^0-9a-zA-Z_]", "_", py.stem)
        enabled = bool(meta.get("enabled", True)) and ok
        if not ok:
            bad.append(f"{py.name}: {why}")
        site = {
            "key": key, "name": name, "type": 3,
            "api": f"{CDN_BASE}/library/py/{py.name}?v=" + hashlib.md5(py.read_bytes()).hexdigest()[:8],
            "searchable": int(meta.get("searchable", 1)),
            "quickSearch": int(meta.get("quickSearch", 0)),
            "filterable": int(meta.get("filterable", 0)),
        }
        if meta.get("ext") is not None:
            site["ext"] = meta["ext"] if isinstance(meta["ext"], str) \
                else json.dumps(meta["ext"], ensure_ascii=False)
        if not meta.get("library_only"):
                modules.append({
                "id": f"library-{key}", "name": name, "type": 3,
                "enabled": enabled, "priority": int(meta.get("priority", 170)),
                "standalone": True, "python": True,
                "primary": {
                    "feed_id": "manual", "feed_name": "library",
                    "feed_priority": int(meta.get("priority", 170)),
                    "feed_role": "primary", "spider_key": "", "spider_url": "",
                    "spider_md5": None, "tvbox": site,
                    "probe": {"type": "local", "path": f"library/py/{py.name}",
                              "optional": False},
                },
            "fallbacks": [],
        })
        if enabled:
            sites.append(site)
        rows.append(f"| {name} | `{py.name}` | {'启用' if enabled else '禁用'} | {why} |")

    (ROOT / "sources/manual/library.json").write_text(
        json.dumps({"modules": modules}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    remote_file = ROOT / "library/remote.json"
    if remote_file.exists():
        sites = sites + json.loads(remote_file.read_text(encoding="utf-8"))
    (ROOT / "dist/library.json").write_text(
        json.dumps({"spider": "", "wallpaper": "", "sites": sites,
                    "lives": [], "parses": [], "flags": [], "ijk": [],
                    "ads": [], "rules": []}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (ROOT / "library/README.md").write_text(
        "# 影视库\n\n把 TVBox Python 源 (.py) 丢进 `library/py/`，运行 "
        "`python3 scripts/library.py`，提交推送即可。\n"
        "可选同名 `.json` 旁车配置 name/key/ext/enabled/priority。\n\n"
        "订阅地址: https://gh-proxy.com/https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/library.json\n\n"
        "| 名称 | 文件 | 状态 | 校验 |\n|---|---|---|---|\n"
        + "\n".join(rows) + "\n", encoding="utf-8")
    print(f"library: {len(modules)} sources, {len(sites)} enabled")
    for b in bad:
        print("BAD", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
