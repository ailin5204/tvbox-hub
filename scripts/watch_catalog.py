#!/usr/bin/env python3
# 星幕影院片库 v2：25 个采集站全用做目录/搜索，能播 7 站优先。
# 输出 dist/watch-index.json（瘦身索引，首页秒开）+ dist/watch-detail-{0..7}.json（详情分片，点开才拉）
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# playable=True 为实测 m3u8 能播的 7 站，其余只做目录补充（国内 IP 可能也能播，播放失败自动换站）
SITES = [
    {"name": "宝盒360", "api": "https://360zy.com/api.php/provide/vod/", "playable": True},
    {"name": "魔都动漫", "api": "https://caiji.moduapi.cc/api.php/provide/vod/", "playable": True},
    {"name": "爱奇艺资源", "api": "https://iqiyizyapi.com/api.php/provide/vod/", "playable": True},
    {"name": "iKun资源", "api": "https://ikzy1.com/api.php/provide/vod/", "playable": True},
    {"name": "爱坤影视", "api": "https://ikunzy.net/api.php/provide/vod?", "playable": True},
    {"name": "大众影视", "api": "https://cdn.dzzyapi.com/api.php/provide/vod/", "playable": True},
    {"name": "ikun资源", "api": "https://ikunzyapi.com/api.php/provide/vod/from/ikm3u8/at/json", "playable": True},
    {"name": "虎牙采集", "api": "https://www.huyaapi.com/api.php/provide/vod/from/hym3u8"},
    {"name": "淘片采集", "api": "https://taopianapi.com/cjapi/mc/vod/json.html"},
    {"name": "暴风影音", "api": "https://app.bfzyapi.com/api.php/provide/vod/"},
    {"name": "百度采集", "api": "https://api.apibdzy.com/api.php/provide/vod/"},
    {"name": "天堂采集", "api": "http://caiji.dyttzyapi.com/api.php/provide/vod/from/dyttm3u8/at/m3u8/"},
    {"name": "暴风直连", "api": "https://bfzyapi.com/api.php/provide/vod/"},
    {"name": "优质采集", "api": "https://api.yyzy-tv.vip/inc/apijson.php"},
    {"name": "U酷资源", "api": "https://api.ukuapi88.com/api.php/provide/vod/from/ukm3u8/"},
    {"name": "暴风镜像", "api": "https://bfzy2.tv/api.php/provide/vod/"},
    {"name": "极速资源", "api": "https://jszyapi.com/api.php/provide/vod/from/jsm3u8"},
    {"name": "无尽资源", "api": "https://api.wujinapi.com/api.php/provide/vod/"},
    {"name": "最大资源", "api": "https://api.zuidapi.com/api.php/provide/vod/from/zuidam3u8/"},
    {"name": "非凡影集", "api": "https://api.ffzyapi.com/api.php/provide/vod/from/ffm3u8/"},
    {"name": "如意资源", "api": "https://cj.rycjapi.com/api.php/provide/vod/"},
    {"name": "巨量资源", "api": "https://api.juliang.live/api/provide/vod/"},
    {"name": "光速资源", "api": "https://api.guangsuapi.com/api.php/provide/vod/from/gsm3u8/"},
    {"name": "最大影视", "api": "https://api.zuidapi.com/api.php/provide/vod/"},
    {"name": "优质资源", "api": "https://api.1080zyku.com/inc/api_mac10.php"},
    {"name": "巨量4K", "api": "https://api.juliang.live/api/provide/vod/", "playable": True},
    {"name": "淘片4K", "api": "https://taopianapi.com/cjapi/mc/vod/json.html", "playable": True},
    {"name": "无尽ME", "api": "https://api.wujinapi.me/api.php/provide/vod/", "playable": True},
    {"name": "豪华资源", "api": "https://hhzyapi.com/api.php/provide/vod/", "playable": True},
    {"name": "红牛3", "api": "https://www.hongniuzy3.com/api.php/provide/vod/", "playable": True},
    {"name": "红牛资源", "api": "https://www.hongniuzy2.com/api.php/provide/vod/", "playable": True},
    {"name": "金鹰点播", "api": "https://jinyingzy.com/api.php/provide/vod/", "playable": True},
    {"name": "虎牙资源", "api": "https://www.huyaapi.com/api.php/provide/vod/", "playable": True},
    {"name": "金鹰资源", "api": "https://jyzyapi.com/api.php/provide/vod/", "playable": True},
    {"name": "百度云", "api": "https://api.apibdzy.com/api.php/provide/vod/", "playable": True},
    {"name": "闪电资源", "api": "https://sdzyapi.com/api.php/provide/vod/", "playable": True},
    {"name": "牛牛点播", "api": "https://api.niuniuzy.me/api.php/provide/vod/", "playable": True},
    {"name": "天涯资源", "api": "https://tyyszy.com/api.php/provide/vod/", "playable": True},
    {"name": "无尽CC", "api": "https://api.wujinapi.cc/api.php/provide/vod/", "playable": True},
]

CUSTOM_SITES = [
    {"name": "瓜子影视", "api": "https://tvbox-hub.netlify.app/spider-api?site=guazi", "playable": True},
    {"name": "文才影视", "api": "https://tvbox-hub.netlify.app/spider-api?site=wencai", "playable": True},
    {"name": "厂长影视", "api": "https://tvbox-hub.netlify.app/spider-api?site=changzhang", "playable": True},
]

ADULT = re.compile(r"伦理|擦边|福利|成人|三级|情色|激情|美女|写真|主播|秀场|直播|黄色|午夜")
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"}
HOT = ["庆余年", "繁花", "狂飙", "三体", "漫长的季节", "甄嬛传", "琅琊榜", "知否",
       "长相思", "莲花楼", "一念关山", "与凤行", "墨雨云间", "唐朝诡事录", "斗罗大陆",
       "斗破苍穹", "完美世界", "凡人修仙传", "仙逆", "遮天", "西游记", "红楼梦",
       "三国演义", "水浒传", "亮剑", "潜伏", "父母爱情", "山海情", "觉醒年代",
       "流浪地球", "战狼", "哪吒", "封神", "消失的她", "孤注一掷", "热辣滚烫",
       "飞驰人生", "熊出没", "喜羊羊", "名侦探柯南", "海贼王", "火影忍者",
       "楚乔传", "延禧攻略", "如懿传", "白鹿原", "平凡的世界", "大江大河", "都挺好",
       "小欢喜", "三十而已", "隐秘的角落", "沉默的真相", "开端", "人世间", "警察荣誉",
       "武林外传", "家有儿女", "爱情公寓", "乡村爱情", "士兵突击", "亮剑", "我的团长我的团",
       "让子弹飞", "功夫", "大话西游", "无间道", "霸王别姬", "活着", "肖申克的救赎",
       "阿甘正传", "泰坦尼克号", "复仇者联盟", "哈利波特", "指环王", "速度与激情",
       "鬼灭之刃", "进击的巨人", "咒术回战", "间谍过家家", "哆啦A梦", "蜡笔小新",
       "奔跑吧", "向往的生活", "明星大侦探", "脱口秀大会", "中国好声音", "歌手"]


def fetch(api, params):
    sep = "&" if "?" in api else "?"
    url = api + sep + urllib.parse.urlencode(params)
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception:
            time.sleep(0.5)
    return {}


def clean(v, si):
    name = (v.get("vod_name") or "").strip()
    if not name or ADULT.search(v.get("type_name") or "") or ADULT.search(name):
        return None
    froms = (v.get("vod_play_from") or "").split("$$$")
    urls = (v.get("vod_play_url") or "").split("$$$")
    play_from, play_url = "", ""
    for i, u in enumerate(urls):
        if ".m3u8" in u:
            play_from = froms[i] if i < len(froms) else "m3u8"
            play_url = u
            break
    if not play_url:
        return None
    try:
        score = float(v.get("vod_douban_score") or 0)
    except Exception:
        score = 0
    upd = int(re.sub(r"\D", "", str(v.get("vod_time") or ""))[:8] or 0)
    return {
        "n": name, "p": v.get("vod_pic") or "", "r": v.get("vod_remarks") or "", "u": upd,
        "y": str(v.get("vod_year") or ""), "a": v.get("vod_area") or "",
        "t": v.get("type_name") or "", "s": score, "site": si,
        "c": re.sub(r"<[^>]+>", "", v.get("vod_content") or "")[:240],
        "actor": (v.get("vod_actor") or "")[:80], "director": (v.get("vod_director") or "")[:40],
        "pf": play_from, "pu": play_url,
    }


def collect_site(si, site):
    out, seen = [], set()
    jobs = [{"ac": "detail", "pg": pg} for pg in range(1, 16)]
    # 分类页：先拿分类表，挑主分类各拉 3 页，补老片/各频道
    cls = fetch(site["api"], {"ac": "list"}).get("class") or []
    main = [c for c in cls if re.search(r"电影|电视剧|综艺|动漫|纪录|国产剧|动作|喜剧|爱情|科幻|悬疑|犯罪|战争|古装|都市|家庭", c.get("type_name") or "")
            and not ADULT.search(c.get("type_name") or "")][:10]
    for c in main:
        for pg in range(1, 4):
            jobs.append({"ac": "detail", "t": c["type_id"], "pg": pg})
    with ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(lambda p: fetch(site["api"], p), jobs))
    for d in results:
        for v in d.get("list") or []:
            if v.get("vod_id") in seen:
                continue
            seen.add(v.get("vod_id"))
            item = clean(v, si)
            if item:
                out.append(item)
    print(site["name"], len(out), flush=True)
    return out


def main():
    with ThreadPoolExecutor(max_workers=8) as ex:
        per_site = list(ex.map(lambda x: collect_site(*x), enumerate(SITES)))
    items = [it for lst in per_site for it in lst]
    # 热门老片：前 10 站搜 HOT 补齐
    have = {(x["site"], x["n"]) for x in items}
    def hot_job(args):
        si, kw = args
        return si, fetch(SITES[si]["api"], {"ac": "detail", "wd": kw})
    with ThreadPoolExecutor(max_workers=16) as ex:
        for si, d in ex.map(hot_job, [(si, kw) for si in range(10) for kw in HOT]):
            for v in (d.get("list") or [])[:3]:
                item = clean(v, si)
                if item and (si, item["n"]) not in have:
                    have.add((si, item["n"]))
                    items.append(item)
    print("raw", len(items))
    # 去重：同名同年最多留 2 份，能播站优先、评分高优先
    groups = {}
    for it in items:
        key = (re.sub(r"\s+", "", it["n"]), it["y"])
        groups.setdefault(key, []).append(it)
    kept = []
    for lst in groups.values():
        lst.sort(key=lambda x: (0 if SITES[x["site"]].get("playable") else 1, -x["s"], -len(x["pu"])))
        kept.extend(lst[:2])
    # 排序：中国大陆最新排前面（年份新→大陆→更新时间→能播→评分），与 watch.html byFresh 一致
    def mainland(x):
        return any(k in x["a"] for k in ("中国大陆", "大陆", "内地")) or "国产" in x["t"] or "大陆" in x["t"]
    kept.sort(key=lambda x: (-(int(x["y"]) if x["y"].isdigit() else 0),
                             0 if mainland(x) else 1, -x.get("u", 0),
                             0 if SITES[x["site"]].get("playable") else 1, -x["s"]))
    print("kept", len(kept), "unique titles", len(groups))
    dist = Path(__file__).resolve().parent.parent / "dist"
    shards = 24
    per = (len(kept) + shards - 1) // shards
    index = []
    for i in range(shards):
        chunk = kept[i * per:(i + 1) * per]
        detail = [{"c": x["c"], "actor": x["actor"], "director": x["director"],
                   "pf": x["pf"], "pu": x["pu"]} for x in chunk]
        (dist / f"watch-detail-{i}.json").write_text(
            json.dumps({"list": detail}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for j, x in enumerate(chunk):
            index.append({"n": x["n"], "p": x["p"], "r": x["r"], "u": x.get("u", 0), "y": x["y"], "a": x["a"],
                          "t": x["t"], "s": x["s"], "site": x["site"], "sh": i, "ix": j})
    (dist / "watch-index.json").write_text(json.dumps(
        {"generated_at": int(time.time()),
         "sites": [{"name": s["name"], "playable": bool(s.get("playable")), "api": s["api"]} for s in SITES + CUSTOM_SITES],
         "list": index}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("index bytes", (dist / "watch-index.json").stat().st_size)


if __name__ == "__main__":
    main()
