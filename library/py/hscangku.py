#!/usr/bin/python
# -*- coding: utf-8 -*-
# 黄色仓库 (hscangku.com / hsck.pw) TVBox 站源
# author: 黄色仓库
#
# 站型判定 (2026-12-12 实测):
#   MacCMS v10 + stui 模板, 采集 API 开放 (/api.php/provide/vod/), 走 API 取数。
#   hscangku.com / hsck.pw 本身是 JS 跳转门, 跳转域名与真实站 host 都会轮换:
#   门页面脚本跳 https://32dXXX.com:8899/?u=<门地址>&p=<path>, 跟随跳转落到真实站
#   (实测当前 https://333.010hsck.cc)。init 后首次取数时解析当前 host:
#   先探已知 host 池, 失败再走跳转门链, 命中后用 API 结构校验 (class 含一级分类) 并缓存;
#   请求失败时失效缓存并重新解析一次。禁止写死单个动态子域无兜底。
# 分类: 导航一级 4 个 (1 日韩AV / 2 国产系列 / 3 欧美 / 4 成人动漫),
#   子分类经各子分类页 active 导航确认父级; 父分类 API 返回 0 条 (内容全在子分类),
#   categoryContent 无子分类选择时并发合并各子分类同页数据按 vod_time 倒序。
#   API class 另有 25 广告 / 27 PA: 不在官网导航, 且 total=0, 不收录。
# 播放: API vod_play_url 直给 m3u8 (单线路 dplayer, 裸 URL 无集名),
#   实测 index.m3u8 200 #EXTM3U, 分片 Range 206 video/mp2t, header 只给 UA -> parse:0。
#   playerContent 实时重取详情拿最新 CDN 地址, 探活失败回退 parse:1, 绝不假 parse:0。
# 配置: {"type": 3, "api": "hscangku.py"}; extend 可选 {"host": "https://当前真实host"} 覆盖解析。
import base64
import gzip
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urljoin, urlparse

from base.spider import Spider as BaseSpider

# 官网真实分类树 (导航一级 + 子分类, 2026-12-12 实测)
CATEGORY_TREE = [
    {"type_id": "1", "type_name": "日韩AV", "children": [
        ("7", "日本有码"), ("8", "无码中文字幕"), ("9", "有码中文字幕"),
        ("10", "日本无码"), ("26", "骑兵破解")]},
    {"type_id": "2", "type_name": "国产系列", "children": [
        ("15", "国产视频")]},
    {"type_id": "3", "type_name": "欧美", "children": [
        ("21", "欧美高清")]},
    {"type_id": "4", "type_name": "成人动漫", "children": [
        ("22", "动漫剧情")]},
]
PARENTS = {c["type_id"]: c for c in CATEGORY_TREE}
CHILD_PARENT = {cid: c["type_id"] for c in CATEGORY_TREE for cid, _ in c["children"]}

# 已知真实 host 池 (实测过, 探活命中即用) 与跳转门 (解析当前 host 的兜底)
HOST_POOL = ["https://333.010hsck.cc"]
GATE_HOSTS = ["http://hscangku.com", "http://hsck.pw"]


class Spider(BaseSpider):
    def getName(self):
        return "黄色仓库"

    def getDependence(self):
        return []

    def setExtendInfo(self, extend):
        self.extend = extend

    def init(self, extend=""):
        self.extend = extend
        self.ua = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")
        self.headers = {"User-Agent": self.ua, "Accept-Language": "zh-CN,zh;q=0.9"}
        self.host = None
        self._extend_host = ""
        if isinstance(extend, dict):
            h = str(extend.get("host") or "").strip().rstrip("/")
            if h.startswith("http"):
                self._extend_host = h
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._ctx = ctx
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(),
            urllib.request.HTTPSHandler(context=ctx))

    # ---------- 基础取数 ----------
    def _fetch(self, url, timeout=15, retries=2, headers=None):
        """返回 (status, final_url, body_bytes); 失败 status=0。"""
        hd = dict(self.headers)
        if headers:
            hd.update(headers)
        last = (0, url, b"")
        for _ in range(max(1, retries)):
            try:
                req = urllib.request.Request(url, headers=hd)
                with self._opener.open(req, timeout=timeout) as r:
                    body = r.read()
                    if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                        try:
                            body = gzip.decompress(body)
                        except Exception:
                            pass
                    return r.status, r.geturl(), body
            except urllib.error.HTTPError as e:
                try:
                    return e.code, url, e.read() if e.fp else b""
                except Exception:
                    return e.code, url, b""
            except Exception as e:
                last = (0, url, str(e).encode("utf-8", "ignore"))
        return last

    def _fetch_text(self, url, timeout=15, retries=2):
        st, final, body = self._fetch(url, timeout=timeout, retries=retries)
        if st != 200:
            return st, final, ""
        return st, final, body.decode("utf-8", "ignore")

    # ---------- 动态 host 解析 ----------
    def _verify_host(self, host):
        """用采集 API 结构校验候选 host 是不是真站 (不只看 200)。"""
        if not host:
            return False
        st, _, body = self._fetch(host + "/api.php/provide/vod/?ac=list",
                                  timeout=10, retries=2)
        if st != 200:
            return False
        try:
            d = json.loads(body.decode("utf-8", "ignore"))
        except Exception:
            return False
        names = {str(c.get("type_name")) for c in d.get("class", [])}
        return "日韩AV" in names and "国产系列" in names

    def _resolve_via_gate(self, gate):
        """跟随跳转门: 门页面 JS -> 跳转域名:8899 -> 真实站, 返回真实 host 或 ''。"""
        st, _, html = self._fetch_text(gate + "/", timeout=12, retries=2)
        if st != 200 or not html:
            return ""
        m = re.search(r'https?://[A-Za-z0-9.-]+(?::\d+)?/\?u=', html)
        if not m:
            # 门页面本身可能已是真实站
            origin = "{0.scheme}://{0.netloc}".format(urlparse(gate))
            return origin if self._verify_host(origin) else ""
        jump = m.group(0) + quote(gate + "/", safe="") + "&p=/"
        st, final, _ = self._fetch(jump, timeout=15, retries=2)
        if st != 200:
            return ""
        origin = "{0.scheme}://{0.netloc}".format(urlparse(final))
        return origin if self._verify_host(origin) else ""

    def _ensure_host(self, force=False):
        if self.host and not force:
            return self.host
        candidates = []
        if self._extend_host:
            candidates.append(self._extend_host)
        candidates += [h for h in HOST_POOL if h not in candidates]
        for host in candidates:
            if self._verify_host(host):
                self.host = host
                return host
        for gate in GATE_HOSTS:
            host = self._resolve_via_gate(gate)
            if host:
                self.host = host
                return host
        # 全部失败时返回池中首个但不缓存, 下次取数重新解析
        return candidates[0] if candidates else HOST_POOL[0]

    def _api(self, params):
        """采集 API 请求; 失败时失效 host 缓存、重新解析并重试一次。"""
        qs = urllib.parse.urlencode(params)
        for attempt in range(2):
            host = self._ensure_host(force=(attempt == 1))
            st, _, body = self._fetch(
                host + "/api.php/provide/vod/?" + qs, timeout=15, retries=2)
            if st == 200 and body:
                try:
                    d = json.loads(body.decode("utf-8", "ignore"))
                    if isinstance(d, dict) and "list" in d:
                        return d
                except Exception:
                    pass
            self.host = None
        return {}

    # ---------- vod_id 打包 (详情失败兜底) ----------
    @staticmethod
    def _pack(obj):
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _unpack(s):
        try:
            s = str(s)
            pad = "=" * (-len(s) % 4)
            return json.loads(base64.urlsafe_b64decode(s + pad).decode("utf-8"))
        except Exception:
            return None

    def _fix(self, url):
        url = (url or "").strip()
        if not url:
            return ""
        if url.startswith("//"):
            return "https:" + url
        return urljoin((self.host or HOST_POOL[0]) + "/", url)

    def _item(self, v):
        vid = str(v.get("vod_id") or "").strip()
        name = (v.get("vod_name") or "").strip()
        if not vid or not name:
            return None
        pic = self._fix(v.get("vod_pic") or "")
        remark = (v.get("vod_remarks") or "").strip()
        return {
            "vod_id": self._pack({"i": vid, "n": name, "p": pic, "r": remark}),
            "vod_name": name,
            "vod_pic": pic,
            "vod_remarks": remark,
            "type_name": (v.get("type_name") or "").strip(),
        }

    def _items(self, rows):
        out = []
        for v in rows or []:
            it = self._item(v)
            if it:
                out.append(it)
        return out

    # ---------- 六方法 ----------
    def homeContent(self, filter):
        class_list = [{"type_id": c["type_id"], "type_name": c["type_name"]}
                      for c in CATEGORY_TREE]
        filters = {}
        for c in CATEGORY_TREE:
            values = [{"n": "全部", "v": ""}]
            values += [{"n": n, "v": cid} for cid, n in c["children"]]
            filters[c["type_id"]] = (
                [{"key": "cate", "name": "栏目", "value": values}]
                if len(values) >= 2 else [])
        d = self._api({"ac": "detail", "pg": 1})
        return {"class": class_list, "list": self._items(d.get("list")),
                "filters": filters}

    def homeVideoContent(self):
        d = self._api({"ac": "detail", "pg": 1})
        return {"list": self._items(d.get("list"))}

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid)
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        sub = ""
        if isinstance(extend, dict):
            sub = str(extend.get("cate") or "").strip()
        if tid in PARENTS:
            child_ids = [cid for cid, _ in PARENTS[tid]["children"]]
            if sub in child_ids:
                return self._category_single(sub, pg)
            return self._category_merge(child_ids, pg)
        # 子分类 id 或未知 tid: 直接按该 tid 查 (未知时 API 返回空, 不冒充数据)
        return self._category_single(tid, pg)

    def _category_single(self, tid, pg):
        d = self._api({"ac": "detail", "t": tid, "pg": pg})
        items = self._items(d.get("list"))
        return {"page": pg,
                "pagecount": int(d.get("pagecount") or pg),
                "limit": int(d.get("limit") or len(items) or 20),
                "total": int(d.get("total") or 0),
                "list": items}

    def _category_merge(self, child_ids, pg):
        """父分类无直接数据: 并发取各子分类同页, 按 vod_time 倒序合并。"""
        def one(cid):
            return self._api({"ac": "detail", "t": cid, "pg": pg})
        results = []
        try:
            with ThreadPoolExecutor(max_workers=min(6, len(child_ids))) as ex:
                results = list(ex.map(one, child_ids))
        except Exception:
            results = [one(cid) for cid in child_ids]
        rows, total, pagecount = [], 0, pg
        for d in results:
            rows += d.get("list") or []
            total += int(d.get("total") or 0)
            pagecount = max(pagecount, int(d.get("pagecount") or pg))
        rows.sort(key=lambda v: str(v.get("vod_time") or ""), reverse=True)
        seen, items = set(), []
        for v in rows:
            vid = str(v.get("vod_id") or "")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            it = self._item(v)
            if it:
                items.append(it)
        return {"page": pg, "pagecount": pagecount,
                "limit": len(items) or 20, "total": total, "list": items}

    def detailContent(self, ids):
        out = []
        for raw in ids if isinstance(ids, list) else [ids]:
            packed = self._unpack(raw) or {}
            vid = str(packed.get("i") or raw or "").strip()
            if not vid:
                continue
            d = self._api({"ac": "detail", "ids": vid})
            rows = d.get("list") or []
            v = rows[0] if rows else {}
            name = (v.get("vod_name") or packed.get("n") or vid).strip()
            pic = self._fix(v.get("vod_pic") or "") or packed.get("p") or ""
            play_from, play_url = self._play_tree(vid, v)
            out.append({
                "vod_id": str(raw),
                "vod_name": name,
                "vod_pic": pic,
                "type_name": (v.get("type_name") or "").strip(),
                "vod_year": str(v.get("vod_year") or ""),
                "vod_area": (v.get("vod_area") or "").strip(),
                "vod_remarks": (v.get("vod_remarks") or packed.get("r") or "").strip(),
                "vod_actor": (v.get("vod_actor") or "").strip(),
                "vod_director": (v.get("vod_director") or "").strip(),
                "vod_content": re.sub(r"<[^>]+>", " ", v.get("vod_content") or "").strip(),
                "vod_play_from": play_from,
                "vod_play_url": play_url,
            })
        return {"list": out}

    def _play_tree(self, vid, v):
        """组装 vod_play_from / vod_play_url, $$$ 分组严格对齐; 永不返回空线路。"""
        froms = [s.strip() for s in str(v.get("vod_play_from") or "").split("$$$")]
        groups = str(v.get("vod_play_url") or "").split("$$$")
        lines = []
        for li, group in enumerate(groups):
            eps = []
            for ei, ep in enumerate([e for e in group.split("#") if e.strip()]):
                ep = ep.strip()
                if "$" in ep:
                    ep_name, ep_url = ep.split("$", 1)
                    ep_name = ep_name.strip() or "第%d集" % (ei + 1)
                    ep_url = ep_url.strip()
                else:
                    ep_name, ep_url = "第%d集" % (ei + 1), ep
                if not ep_url:
                    continue
                ep_id = self._pack({"i": vid, "l": li, "e": ei, "u": ep_url})
                eps.append("%s$%s" % (ep_name, ep_id))
            if eps:
                src = froms[li] if li < len(froms) and froms[li] else "线路%d" % (li + 1)
                if src in ("选择播放源", "播放线路", "展开", "收起", "立即播放"):
                    src = "线路%d" % (li + 1)
                lines.append((src, "#".join(eps)))
        if not lines:
            # 详情接口失败/无播放数据: 至少给一条线路, playerContent 再实时解析
            ep_id = self._pack({"i": vid, "l": 0, "e": 0, "u": ""})
            lines = [("默认线路", "第1集$%s" % ep_id)]
        return ("$$$".join(s for s, _ in lines),
                "$$$".join(u for _, u in lines))

    def searchContent(self, key, quick, pg="1"):
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        d = self._api({"ac": "detail", "wd": str(key), "pg": pg})
        items = self._items(d.get("list"))
        return {"page": pg,
                "pagecount": int(d.get("pagecount") or pg),
                "limit": int(d.get("limit") or len(items) or 20),
                "total": int(d.get("total") or 0),
                "list": items}

    # ---------- 播放 ----------
    def _is_media(self, url):
        p = urlparse(url or "")
        return p.scheme in ("http", "https") and bool(
            re.search(r"\.(?:m3u8|mp4)(?:$|[?#])", p.path, re.I))

    def _probe_media(self, url):
        """Range GET 验证媒体: m3u8 须含 #EXTM3U, mp4 须 video/* 或 ftyp。"""
        if not self._is_media(url):
            return False
        for _ in range(2):
            st, final, body = self._fetch(
                url, timeout=12, retries=1,
                headers={"Range": "bytes=0-4095"})
            if st in (200, 206) and body:
                if re.search(r"\.m3u8(?:$|[?#])", urlparse(final).path, re.I):
                    if b"#EXTM3U" in body:
                        return True
                elif b"ftyp" in body[:16]:
                    return True
        return False

    def _fresh_episode_url(self, vid, line_idx, ep_idx):
        d = self._api({"ac": "detail", "ids": vid})
        rows = d.get("list") or []
        if not rows:
            return ""
        groups = str(rows[0].get("vod_play_url") or "").split("$$$")
        if line_idx >= len(groups):
            return ""
        eps = [e for e in groups[line_idx].split("#") if e.strip()]
        if ep_idx >= len(eps):
            return ""
        ep = eps[ep_idx].strip()
        return ep.split("$", 1)[1].strip() if "$" in ep else ep

    def playerContent(self, flag, id, vipFlags):
        packed = self._unpack(id) or {}
        vid = str(packed.get("i") or "")
        url = ""
        if vid:
            url = self._fresh_episode_url(
                vid, int(packed.get("l") or 0), int(packed.get("e") or 0))
        if not url:
            url = str(packed.get("u") or "")
        url = self._fix(url) if url else ""
        if url and self._is_media(url):
            parse = 0 if self._probe_media(url) else 1
            return {"parse": parse, "url": url,
                    "header": {"User-Agent": self.ua}}
        if url:
            return {"parse": 1, "url": url,
                    "header": {"User-Agent": self.ua}}
        # 兜底: 站内播放页 (parse:1 交壳解析), 不返回空
        host = self._ensure_host()
        play_page = "%s/v5/%s-%d-%d.html" % (
            host, vid, int(packed.get("l") or 0) + 1, int(packed.get("e") or 0) + 1)
        return {"parse": 1, "url": play_page,
                "header": {"User-Agent": self.ua}}
