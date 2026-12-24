#!/usr/bin/env python3
"""琳琳私有源: own gateway + direct MacCMS APIs, no upstream config."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
u = json.loads((ROOT / "state/upstreams.json").read_text(encoding="utf-8"))["upstreams"][:15]
sites = [{"key": "linlin_gateway", "name": "琳琳私有·聚合", "type": 1,
          "api": "https://tvbox-hub.netlify.app/api.php/provide/vod/",
          "searchable": 1, "quickSearch": 1, "filterable": 1}]
for x in u:
    sites.append({"key": "linlin_" + x["key"], "name": "琳琳私有·" + x["name"].strip(),
                  "type": 1, "api": x["api"], "searchable": 1,
                  "quickSearch": 1, "filterable": 1})
cfg = {"spider": "", "wallpaper": "", "sites": sites, "lives": [],
       "parses": [], "flags": [], "ijk": [], "ads": [], "rules": []}
(ROOT / "dist/private.json").write_text(
    json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"private: {len(sites)} sites")
