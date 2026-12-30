#!/usr/bin/env python3
# 生成星幕影院预置片库 dist/watch-catalog.json
# 采集站接口无 CORS，浏览器直连被拦；片库走 jsDelivr（带 CORS）作兜底数据通道。
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SITES = [
    {"name": "宝盒360", "api": "https://360zy.com/api.php/provide/vod/"},
    {"name": "魔都动漫", "api": "https://caiji.moduapi.cc/api.php/provide/vod/"},
    {"name": "爱奇艺资源", "api": "https://iqiyizyapi.com/api.php/provide/vod/"},
    {"name": "iKun资源", "api": "https://ikzy1.com/api.php/provide/vod/"},
    {"name": "爱坤影视", "api": "https://ikunzy.net/api.php/provide/vod?"},
    {"name": "大众影视", "api": "https://cdn.dzzyapi.com/api.php/provide/vod/"},
    {"name": "ikun资源", "api": "https://ikunzyapi.com/api.php/provide/vod/from/ikm3u8/at/json"},
]
ADULT = re.compile(r"伦理|擦边|福利|成人|三级|情色|激情|美女|写真|主播|秀场|直播")
KEEP = ["vod_id", "vod_name", "vod_pic", "vod_remarks", "vod_year", "vod_area",
        "vod_lang", "type_name", "type_id", "vod_douban_score", "vod_content",
        "vod_play_from", "vod_play_url", "vod_actor", "vod_director"]
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"}


def fetch(api, params):
    sep = "&" if "?" in api else "?"
    url = api + sep + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


HOT = ["庆余年", "繁花", "狂飙", "三体", "漫长的季节", "甄嬛传", "琅琊榜", "知否",
       "长相思", "莲花楼", "一念关山", "与凤行", "墨雨云间", "唐朝诡事录", "斗罗大陆",
       "斗破苍穹", "完美世界", "凡人修仙传", "仙逆", "遮天", "西游记", "红楼梦",
       "三国演义", "水浒传", "亮剑", "潜伏", "父母爱情", "山海情", "觉醒年代",
       "流浪地球", "战狼", "哪吒", "封神", "消失的她", "孤注一掷", "热辣滚烫",
       "飞驰人生", "熊出没", "喜羊羊", "名侦探柯南", "海贼王", "火影忍者"]


def trim(item):
    # 只保留第一条 m3u8 线路，减小片库体积
    froms = (item.get("vod_play_from") or "").split("$$$")
    urls = (item.get("vod_play_url") or "").split("$$$")
    for i, u in enumerate(urls):
        if ".m3u8" in u:
            item["vod_play_from"] = froms[i] if i < len(froms) else "m3u8"
            item["vod_play_url"] = u
            break
    item["vod_content"] = re.sub(r"<[^>]+>", "", item.get("vod_content") or "")[:300]
    return item


def main():
    items = []
    for si, site in enumerate(SITES):
        seen = set()
        def _pg(pg, site=site):
            try:
                return fetch(site["api"], {"ac": "detail", "pg": pg})
            except Exception:
                return {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            pages = list(ex.map(_pg, range(1, 9)))
        for pg, d in enumerate(pages, 1):
            lst = d.get("list") or []
            if not lst:
                continue
            for v in lst:
                if not v.get("vod_name") or ADULT.search(v.get("type_name") or ""):
                    continue
                if v["vod_id"] in seen:
                    continue
                seen.add(v["vod_id"])
                item = trim({k: v.get(k, "") for k in KEEP})
                item["site"] = si
                items.append(item)
            print(site["name"], "pg", pg, len(lst))
    # 热门老片搜进来，保证搜片名能命中
    have = {(x["site"], x["vod_id"]) for x in items}
    for si, site in enumerate(SITES[:3]):
        def _hot(kw, site=site):
            try:
                return fetch(site["api"], {"ac": "detail", "wd": kw})
            except Exception:
                return {}
        with ThreadPoolExecutor(max_workers=10) as ex:
            hot_results = list(ex.map(_hot, HOT))
        for d in hot_results:
            for v in (d.get("list") or [])[:3]:
                if not v.get("vod_name") or (si, v["vod_id"]) in have:
                    continue
                if ADULT.search(v.get("type_name") or ""):
                    continue
                have.add((si, v["vod_id"]))
                item = trim({k: v.get(k, "") for k in KEEP})
                item["site"] = si
                items.append(item)
        print(site["name"], "hot done", len(items))
    # 拆 4 份，单文件过大推送/加载都吃力
    dist = Path(__file__).resolve().parent.parent / "dist"
    per = (len(items) + 3) // 4
    total = 0
    for i in range(4):
        out = {"generated_at": int(time.time()), "sites": [s["name"] for s in SITES],
               "list": items[i * per:(i + 1) * per]}
        p = dist / f"watch-catalog-{i}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        total += p.stat().st_size
    print("total", len(items), "bytes", total)


if __name__ == "__main__":
    main()
