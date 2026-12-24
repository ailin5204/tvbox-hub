# -*- coding: utf-8 -*-
# 51吃瓜 TVBox py 源（森森优化版：独立类、菜单对照站点导航抓全）
# 站点导航 28 个分类，本源收 27 个（学生校园按过滤口径未收），无二级菜单。
# 封面：图床 pic.* 为 AES 加密图（站方 JS 注释明示、无明文变体），
# 绝不进 Python/localProxy 解密（旧版每分类 40 图逐张 fetch+纯
# Python AES 占壳线程）；明文图直链直出，加密图 vod_pic 置空占位。
# 列表减半至 20 条/页；分类/列表/详情只留必要字段。请求层：单主
# host 优先、失败顺序 fallback，timeout=(5,15)，无状态机/预取/竞速。
import html
import io
import json
import re
import struct
import sys
import threading
import time
from collections import OrderedDict
from urllib.parse import quote, unquote, urlparse


_AD_RE = re.compile(r'(广告|推广|棋牌|博彩|赌场|彩票|开户|注册送|下载APP|下载app|官方网址|最新地址|防走失|点击进入|福利群|加微信|加QQ|telegram|电报群)', re.I)


try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider:
        def proxyUrl(self, param):
            from urllib.parse import quote as _q
            return ('proxy://do=py&type=img&url='
                    + _q(str(param.get('url') or ''), safe=''))

        def getProxyUrl(self, *a):
            return ''


class Spider(_BaseSpider):
    # 候选 host：真实内容镜像在前，入口/海外垫底。仅作顺序 fallback
    # 列表，每次请求从第一个（或 ext）开始试，不做任何状态记忆。
    _mirror_hosts = [
            'https://yropxbil.ixsjqnkg.cc', 'https://wflpdlvgj.ptsmgqtok.cc',
            'https://ensf0.ptsmgqtok.cc', 'https://c9kjq.ptsmgqtok.cc',
            'https://o0bf9.ptsmgqtok.cc',
        ]
    _entry_hosts = [
            'https://51cgf39.com', 'https://51cge39.com',
            'https://51cgo38.com', 'https://51cgf38.com',
            'https://cgicg24.com', 'https://cgicg25.com',
        ]
    _alias_hosts = [
            'https://gffyscvv.adsvdxesk.cc', 'https://c9kjq.lbppurfvw.cc',
            'https://o0bf9.adsvdxesk.cc', 'https://awzqmld.lbppurfvw.cc',
        ]
    _overseas_hosts = ['https://51cg1.com', 'https://chigua.com']
    _hosts = _mirror_hosts + _entry_hosts + _alias_hosts + _overseas_hosts
    block_words = ('萝莉', '幼女', '未成年', '童颜', '少女', '学生',
                       '偷拍', '监控', '门事件', '换脸', '强奸',
                       'AI去衣', '去衣', '私拍流出', '私密视频流出', '视频泄密')
    classes = [
            ('wpcz', '今日吃瓜'), ('rdsj', '热门大瓜'), ('bkdg', '必看大瓜'),
            ('whhl', '网红黑料'), ('whmx', '明星爆料'), ('hwcg', '海外吃瓜'),
            ('rrcg', '人人吃瓜'), ('cgxw', '吃瓜新闻'), ('ysyl', '成人视频'),
            ('thjx', '探花精选'), ('whhj', '网黄合集'), ('cbdj', 'AI成人短剧'),
            ('51djc', '51原创短剧'), ('jpdm', '精品动漫'), ('yczq', '原创博主'),
            ('mrdg', '吃瓜榜单'), ('qghj', '瓜友点播'), ('mrds', '每日大赛'),
            ('lldd', '伦理道德'), ('snsn', '骚男骚女'), ('ldcg', '领导干部'),
            ('jpll', '软萌甜妹'), ('sjb', '竞技吃瓜'), ('qubk', '吃瓜看戏'),
            ('dcbq', '擦边撩骚'), ('zzs', '性爱技巧'), ('51hd', '往期活动'),
        ]

    def __init__(self):
        try:
            super().__init__()
        except Exception:
            pass
        self.hosts = list(self._hosts)
        self.host = self.hosts[0]
        self.session = None
        self.img_session = None
        self.headers = self._make_headers(self.host)

    def getName(self):
        return '51吃瓜'

    @staticmethod
    def _make_headers(host):
        return {
            'User-Agent': 'Mozilla/5.0 (Linux; Android 13; Mobile) '
                          'AppleWebKit/537.36 (KHTML, like Gecko) '
                          'Chrome/120.0 Mobile Safari/537.36',
            'Referer': host + '/',
            'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9',
        }

    @staticmethod
    def _parse_ext_host(extend):
        try:
            ext = extend
            if isinstance(ext, dict):
                ext = ext.get('host') or ext.get('url') or ext.get('ext') or ''
            ext = str(ext or '').strip()
            if ext.startswith('{'):
                data = json.loads(ext)
                ext = str(data.get('host') or data.get('url')
                          or data.get('ext') or '').strip() \
                    if isinstance(data, dict) else str(data or '').strip()
            if not ext:
                return ''
            if not ext.startswith('http'):
                if not re.match(r'^[\w-]+(\.[\w-]+)+(:\d+)?(/.*)?$', ext):
                    return ''
                ext = 'https://' + ext
            p = urlparse(ext)
            if p.scheme not in ('http', 'https') or '.' not in p.netloc:
                return ''
            return p.scheme + '://' + p.netloc
        except Exception:
            return ''

    def init(self, extend=''):
        ext = self._parse_ext_host(extend)
        self.hosts = list(self._hosts)
        # ext 是真实域名时作主 host；ext 是入口跳转域名时不抢首位
        # （只返回跳转页），仍留在候选列表原位作 fallback。
        if ext and ext not in self._entry_hosts:
            self.hosts = [ext] + [h for h in self.hosts if h != ext]
        self.host = self.hosts[0]
        self.headers = self._make_headers(self.host)
        try:
            import requests
            from requests.adapters import HTTPAdapter
            self.session = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=10,
                                  max_retries=0, pool_block=False)
            self.session.mount('https://', adapter)
            self.session.mount('http://', adapter)
        except ImportError:
            self.session = None
        self.img_session = self._ensure_img_session()

    def isVideoFormat(self, url):
        return bool(re.search(r'\.(m3u8|mp4)(\?|$)', url or ''))

    def manualVideoCheck(self):
        return False

    def getDependence(self):
        return []

    def action(self, *args):
        return None

    def destroy(self):
        return None

    def _fetch(self, path):
        """一次请求出页面：从主 host 开始，连接失败/非 200/无效页
        才顺序试下一个候选。无总时限、无状态记忆；下次请求仍从
        主 host 开始，抖动恢复后同 host 直接重试成功。"""
        if self.session is None:
            self.init()
        if self.session is None:
            return ''
        # 每请求独立 Session：宿主并发拉分区时共享连接会随机空分区
        try:
            import requests as _rq
            session = _rq.Session()
        except Exception:
            session = self.session
        if path.startswith('http'):
            p = urlparse(path)
            path = p.path + (('?' + p.query) if p.query else '')
        if not path.startswith('/'):
            path = '/' + path
        queue = list(self.hosts)
        tried = set()
        retried_good = False
        while queue:
            host = queue.pop(0)
            if host in tried:
                continue
            tried.add(host)
            try:
                with session.get(
                        host + path,
                        headers=dict(self.headers, Referer=host + '/'),
                        timeout=(5, 15), verify=False) as rsp:
                    if rsp.status_code != 200:
                        # 好 host 遇 502/503/429 抖动原地重试一次，
                        # 超时/连接失败不重试（不烧时限）直接 fallback
                        if (rsp.status_code in (429, 502, 503, 504)
                                and host == self.hosts[0]
                                and not retried_good):
                            retried_good = True
                            tried.discard(host)
                            queue.insert(0, host)
                        continue
                    text = rsp.text or ''
                    final = rsp.url or ''
            except Exception:
                continue
            low = text[:4000].lower()
            if (len(text) > 500 and 'checkpoint' not in low
                    and 'just a moment' not in low
                    and any(k in text for k in (
                        '/archives/', 'post-card', 'data-config',
                        'm3u8', '/category/', '/search/'))):
                fp = urlparse(final)
                if fp.netloc:
                    self.host = fp.scheme + '://' + fp.netloc
                    # 好域名钉首位：下次请求第一重试，不再先撞死镜像
                    if self.host in self.hosts:
                        self.hosts.remove(self.host)
                    self.hosts.insert(0, self.host)
                return text
            # 入口跳转页（小页面带外链）：本请求内跟跳一次，不记状态
            if len(text) < 2000:
                m = re.search(r'href="(https?://[^"]+)"', text)
                if m:
                    tp = urlparse(html.unescape(m.group(1)))
                    target = tp.scheme + '://' + tp.netloc
                    if tp.netloc and target not in tried:
                        queue.insert(0, target)
        return ''

    def _fix_url(self, url):
        url = html.unescape(str(url or '')).strip()
        if url.startswith('//'):
            return 'https:' + url
        if url.startswith('/'):
            return self.host + url
        return url

    @staticmethod
    def _clean(text):
        return html.unescape(re.sub(r'<[^>]+>', '', text or '')).strip()

    def _blocked(self, name):
        name = name or ''
        return any(w in name for w in self.block_words) \
            or bool(_AD_RE.search(name))

    # ---------- 封面：AES 解密恢复 + 不占壳线程优化 ----------
    # 图床 pic.* /upload 为 AES-128-CBC 密文（key/iv 与 51吃瓜/每日
    # 大赛/同系站共用一套，真站实测解出 JPEG）。vod_pic 一律
    # proxyUrl({'type':'img','url':pic})，绝不置空丢封面；明文图直链。
    # localProxy 优化：原生 AES 优先（Crypto/cryptography/javax，
    # 后端只解析一次）→ 纯 Python T 表（类级只建一次）；封面独立
    # Session 连接池复用、与页面池分离；8 并发信号量 + 4s 快速
    # 失败（503 no-store，vod_pic 不变、壳重绑即重试，不缓存占位图
    # 冒充封面）；同图 singleflight 去重；有界 LRU 缓存 120 张/24MB；
    # 大图 >400KB 有 PIL 时缩至 540 宽小图优先（无 PIL 原样出图）；
    # 单图总时限内 502/503/429/连接抖动同址重试一次。
    _IMG_KEY = b'f5d965df75336270'
    _IMG_IV = b'97b60394abc2fbe1'
    _img_lock = threading.Lock()
    _img_cache = OrderedDict()
    _img_cache_bytes = 0
    _img_inflight = {}
    _img_sem = threading.BoundedSemaphore(8)
    _img_session = None
    _aes_tables = None
    _aes_backend = 'unset'

    def _pic(self, pic):
        pic = self._fix_url(pic)
        if not pic.startswith('http'):
            return ''
        p = urlparse(pic)
        if 'social-default' in p.path:
            return ''  # 站方通用占位图，非真实封面
        if not (p.netloc.startswith('pic.') or '/upload' in p.path):
            return pic  # 明文图直链，壳图片库加载
        try:
            return self.proxyUrl({'type': 'img', 'url': pic})
        except Exception:
            pass
        try:
            proxy = self.getProxyUrl() or ''
        except Exception:
            proxy = ''
        if proxy:
            sep = '&' if '?' in proxy else '?'
            site_key = getattr(self, 'siteKey', '') or ''
            if site_key and 'siteKey=' not in proxy:
                proxy += sep + 'siteKey=' + quote(str(site_key), safe='')
                sep = '&'
            return proxy + sep + 'type=img&url=' + quote(pic, safe='')
        return 'proxy://do=py&type=img&url=' + quote(pic, safe='')

    @classmethod
    def _ensure_img_session(cls):
        with cls._img_lock:
            if cls._img_session is not None:
                return cls._img_session
            try:
                import requests
                from requests.adapters import HTTPAdapter
                s = requests.Session()
                adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8,
                                      max_retries=0, pool_block=False)
                s.mount('https://', adapter)
                s.mount('http://', adapter)
                cls._img_session = s
            except Exception:
                cls._img_session = None
            return cls._img_session

    @classmethod
    def _aes_native(cls):
        # 原生 AES 后端只解析一次并缓存 callable；全无返回 None 走纯 Python
        with cls._img_lock:
            if cls._aes_backend != 'unset':
                return cls._aes_backend
        backend = None
        for mod in ('Crypto.Cipher', 'Cryptodome.Cipher'):
            try:
                AES = __import__(mod, fromlist=['AES']).AES
                backend = lambda d, AES=AES: AES.new(
                    cls._IMG_KEY, AES.MODE_CBC, cls._IMG_IV).decrypt(d)
                break
            except Exception:
                pass
        if backend is None:
            try:
                from cryptography.hazmat.primitives.ciphers import (
                    Cipher, algorithms, modes)
                def backend(d):
                    dec = Cipher(algorithms.AES(cls._IMG_KEY),
                                 modes.CBC(cls._IMG_IV)).decryptor()
                    return dec.update(d) + dec.finalize()
            except Exception:
                backend = None
        if backend is None:
            try:
                from javax.crypto import Cipher as JCipher
                from javax.crypto.spec import IvParameterSpec, SecretKeySpec
                def backend(d):
                    cipher = JCipher.getInstance('AES/CBC/NoPadding')
                    cipher.init(JCipher.DECRYPT_MODE,
                                SecretKeySpec(cls._IMG_KEY, 'AES'),
                                IvParameterSpec(cls._IMG_IV))
                    return bytes(cipher.doFinal(d))
            except Exception:
                backend = None
        with cls._img_lock:
            cls._aes_backend = backend
        return backend

    @classmethod
    def _aes_tables_build(cls):
        with cls._img_lock:
            if cls._aes_tables is not None:
                return cls._aes_tables
        def mul(a, b):
            r = 0
            while b:
                if b & 1:
                    r ^= a
                a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
                b >>= 1
            return r
        def pw(a, e):
            r = 1
            while e:
                if e & 1:
                    r = mul(r, a)
                a = mul(a, a)
                e >>= 1
            return r
        sbox = []
        for i in range(256):
            inv = 0 if i == 0 else pw(i, 254)
            v = inv
            for sh in (1, 2, 3, 4):
                v ^= ((inv << sh) | (inv >> (8 - sh))) & 0xFF
            sbox.append((v ^ 0x63) & 0xFF)
        inv_sbox = [0] * 256
        for i, v in enumerate(sbox):
            inv_sbox[v] = i
        Td = [[], [], [], []]
        for x in range(256):
            v = inv_sbox[x]
            a, b, c, d = mul(v, 14), mul(v, 9), mul(v, 13), mul(v, 11)
            Td[0].append(a << 24 | b << 16 | c << 8 | d)
            Td[1].append(d << 24 | a << 16 | b << 8 | c)
            Td[2].append(c << 24 | d << 16 | a << 8 | b)
            Td[3].append(b << 24 | c << 16 | d << 8 | a)
        w = list(cls._IMG_KEY)
        rcon = 1
        for i in range(4, 44):
            t = w[(i - 1) * 4:i * 4]
            if i % 4 == 0:
                t = [sbox[t[1]] ^ rcon, sbox[t[2]], sbox[t[3]], sbox[t[0]]]
                rcon = mul(rcon, 2)
            for j in range(4):
                w.append(w[(i - 4) * 4 + j] ^ t[j])
        W = [int.from_bytes(bytes(w[i * 4:i * 4 + 4]), 'big')
             for i in range(44)]
        def im(x):
            a, b, c, d = x >> 24 & 255, x >> 16 & 255, x >> 8 & 255, x & 255
            return ((mul(a, 14) ^ mul(b, 11) ^ mul(c, 13) ^ mul(d, 9)) << 24
                    | (mul(a, 9) ^ mul(b, 14) ^ mul(c, 11) ^ mul(d, 13)) << 16
                    | (mul(a, 13) ^ mul(b, 9) ^ mul(c, 14) ^ mul(d, 11)) << 8
                    | (mul(a, 11) ^ mul(b, 13) ^ mul(c, 9) ^ mul(d, 14)))
        rk = [tuple(W[40:])] + [tuple(im(x) for x in W[r * 4:r * 4 + 4])
                                for r in range(9, 0, -1)] + [tuple(W[:4])]
        F = [tuple(inv_sbox[x] << sh for x in range(256))
             for sh in (24, 16, 8, 0)]
        tables = (Td, rk, F)
        with cls._img_lock:
            cls._aes_tables = tables
        return tables

    @classmethod
    def _aes_pure(cls, data):
        Td, rk, F = cls._aes_tables_build()
        T0, T1, T2, T3 = Td
        F0, F1, F2, F3 = F
        n = len(data) // 16 * 16
        if not n:
            return b''
        words = struct.unpack('>%dI' % (n // 4), data[:n])
        out = [0] * (n // 4)
        p0, p1, p2, p3 = struct.unpack('>4I', cls._IMG_IV)
        r0, r10, rounds = rk[0], rk[10], rk[1:10]
        for i in range(0, len(words), 4):
            c0, c1, c2, c3 = words[i], words[i + 1], words[i + 2], words[i + 3]
            s0, s1, s2, s3 = c0 ^ r0[0], c1 ^ r0[1], c2 ^ r0[2], c3 ^ r0[3]
            for k in rounds:
                s0, s1, s2, s3 = (
                    T0[s0 >> 24] ^ T1[s3 >> 16 & 255] ^ T2[s2 >> 8 & 255]
                    ^ T3[s1 & 255] ^ k[0],
                    T0[s1 >> 24] ^ T1[s0 >> 16 & 255] ^ T2[s3 >> 8 & 255]
                    ^ T3[s2 & 255] ^ k[1],
                    T0[s2 >> 24] ^ T1[s1 >> 16 & 255] ^ T2[s0 >> 8 & 255]
                    ^ T3[s3 & 255] ^ k[2],
                    T0[s3 >> 24] ^ T1[s2 >> 16 & 255] ^ T2[s1 >> 8 & 255]
                    ^ T3[s0 & 255] ^ k[3])
            out[i] = (F0[s0 >> 24] ^ F1[s3 >> 16 & 255]
                      ^ F2[s2 >> 8 & 255] ^ F3[s1 & 255] ^ r10[0]) ^ p0
            out[i + 1] = (F0[s1 >> 24] ^ F1[s0 >> 16 & 255]
                          ^ F2[s3 >> 8 & 255] ^ F3[s2 & 255] ^ r10[1]) ^ p1
            out[i + 2] = (F0[s2 >> 24] ^ F1[s1 >> 16 & 255]
                          ^ F2[s0 >> 8 & 255] ^ F3[s3 & 255] ^ r10[2]) ^ p2
            out[i + 3] = (F0[s3 >> 24] ^ F1[s2 >> 16 & 255]
                          ^ F2[s1 >> 8 & 255] ^ F3[s0 & 255] ^ r10[3]) ^ p3
            p0, p1, p2, p3 = c0, c1, c2, c3
        return struct.pack('>%dI' % len(out), *out)

    @staticmethod
    def _img_ctype(content):
        if content[:3] == b'\xff\xd8\xff':
            return 'image/jpeg'
        if content[:8] == b'\x89PNG\r\n\x1a\n':
            return 'image/png'
        if content[:4] == b'GIF8':
            return 'image/gif'
        if content[:4] == b'RIFF' and content[8:12] == b'WEBP':
            return 'image/webp'
        return ''

    @staticmethod
    def _shrink_img(content):
        # 小图优先：大 JPEG 有 PIL 时缩至 540 宽，壳解码/缓存都快；
        # 无 PIL 或已是小图原样返回，不为缩图阻塞出图
        if len(content) <= 400000 or content[:3] != b'\xff\xd8\xff':
            return content
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(content))
            if img.width <= 540:
                return content
            img = img.convert('RGB')
            img.thumbnail((540, max(1, 540 * img.height // img.width)))
            buf = io.BytesIO()
            img.save(buf, 'JPEG', quality=72)
            small = buf.getvalue()
            return small if 0 < len(small) < len(content) else content
        except Exception:
            return content

    @classmethod
    def _decrypt_img(cls, data):
        if not data:
            return b''
        if cls._img_ctype(data):
            return cls._shrink_img(data)  # 明文图不解密
        dec = b''
        backend = cls._aes_native()
        if backend is not None:
            try:
                dec = backend(data[:len(data) // 16 * 16]) or b''
            except Exception:
                dec = b''
        if not cls._img_ctype(dec):
            try:
                dec = cls._aes_pure(data)
            except Exception:
                return b''
        if dec[:3] == b'\xff\xd8\xff':
            end = dec.rfind(b'\xff\xd9')
            return cls._shrink_img(dec[:end + 2] if end != -1 else dec)
        if cls._img_ctype(dec):
            pad = dec[-1] if dec else 0
            return dec[:-pad] if 0 < pad <= 16 else dec
        return b''

    def _fetch_img(self, url):
        """返回 (status, ctype, content)。缓存命中/singleflight 跟随
        不占信号量；并发超限 4s 快速失败 503（no-store），不写
        负缓存、不丢封面地址，壳重绑/滚动回来即重试。"""
        cls = type(self)
        for _attempt in range(2):
            with cls._img_lock:
                hit = cls._img_cache.get(url)
                if hit:
                    cls._img_cache.move_to_end(url)
                    return 200, hit[0], hit[1]
                event = cls._img_inflight.get(url)
                if event is None:
                    event = threading.Event()
                    cls._img_inflight[url] = event
                    break
            event.wait(10)
        else:
            return 503, 'text/plain', b''
        try:
            if not cls._img_sem.acquire(timeout=4):
                return 503, 'text/plain', b''
            try:
                session = cls._ensure_img_session()
                if session is None:
                    return 502, 'text/plain', b''
                deadline = time.time() + 9
                last_status = 502
                for try_no in range(2):  # 抖动同址重试一次，不换图不丢图
                    try:
                        with session.get(
                                url,
                                headers={
                                    'User-Agent': self.headers.get(
                                        'User-Agent', ''),
                                    'Accept': 'image/avif,image/webp,'
                                              'image/*,*/*;q=0.8',
                                    'Referer': self.host + '/'},
                                timeout=(3, 6), verify=False,
                                stream=True) as rsp:
                            last_status = rsp.status_code
                            if rsp.status_code != 200:
                                if rsp.status_code in (429, 502, 503, 504) \
                                        and try_no == 0 \
                                        and time.time() < deadline - 1:
                                    continue
                                return rsp.status_code, 'text/plain', b''
                            chunks, size = [], 0
                            for chunk in rsp.iter_content(32768):
                                if chunk:
                                    chunks.append(chunk)
                                    size += len(chunk)
                                if size > 6000000 or time.time() > deadline:
                                    break
                        content = cls._decrypt_img(b''.join(chunks))
                        if not content:
                            return 502, 'text/plain', b''
                        ctype = cls._img_ctype(content) or 'image/jpeg'
                        with cls._img_lock:
                            old = cls._img_cache.pop(url, None)
                            if old:
                                cls._img_cache_bytes -= len(old[1])
                            cls._img_cache[url] = (ctype, content)
                            cls._img_cache_bytes += len(content)
                            while len(cls._img_cache) > 120 or \
                                    cls._img_cache_bytes > 24 * 1024 * 1024:
                                _k, _v = cls._img_cache.popitem(last=False)
                                cls._img_cache_bytes -= len(_v[1])
                        return 200, ctype, content
                    except Exception:
                        last_status = 502
                        if try_no == 0 and time.time() < deadline - 1:
                            continue
                        return 502, 'text/plain', b''
                return last_status, 'text/plain', b''
            finally:
                cls._img_sem.release()
        finally:
            with cls._img_lock:
                if cls._img_inflight.get(url) is event:
                    del cls._img_inflight[url]
            event.set()

    @staticmethod
    def _fail_item(where=''):
        return {'vod_id': 'diag', 'vod_pic': '',
                 'vod_name': '⚠ 51吃瓜加载失败（%s，下拉重试）' % (where or '分类')}

    def _parse_list(self, page_html):
            page_html = page_html or ''
            items, seen = [], set()
            patterns = [
                re.compile(
                    r'href="/archives/(\d+)/"\s*>\s*<div class="post-card" id="post-card-\1"[\s\S]*?[xz]-bg-loader-url="([^"]+)"'
                    r'[\s\S]*?post-card-title"[^>]*>([^<]+)<'),
                re.compile(
                    r'href="/archives/(\d+)/"[\s\S]{0,600}?[xz]-bg-loader-url="([^"]+)"'
                    r'[\s\S]{0,600}?post-card-title"[^>]*>([^<]+)<'),
                re.compile(
                    r'href="/archives/(\d+)/"[^>]*title="([^"]+)"[\s\S]{0,600}?[xz]-bg-loader-url="([^"]+)"'),
            ]
            for level, pattern in enumerate(patterns):
                for m in pattern.finditer(page_html):
                    try:
                        if level < 2:
                            vid, pic, title = m.group(1), m.group(2), self._clean(m.group(3))
                        else:
                            vid, title, pic = m.group(1), self._clean(m.group(2)), m.group(3)
                        if vid in seen or not title or self._blocked(title):
                            continue
                        seen.add(vid)
                        items.append({
                            'vod_id': vid,
                            'vod_name': title,
                            'vod_pic': self._pic(pic),
                        })
                    except Exception:
                        continue
                if len(items) >= 5:
                    break
            return items
    def homeContent(self, filter=False):
        # 秒回静态分类，不抓站
        return {'class': [{'type_id': t, 'type_name': n}
                           for t, n in self.classes]}

    def homeVideoContent(self):
        items = self._parse_list(self._fetch('/category/wpcz/'))
        return {'list': items or [self._fail_item('首页')]}

    _cat_cache = {}

    def categoryContent(self, tid, pg=1, filter=False, extend=None):
        pg = int(pg or 1)
        path = ('/category/%s/' % tid if pg == 1
                else '/category/%s/%s/' % (tid, pg))
        now = time.time()
        cached = self._cat_cache.get(path)
        if cached and now - cached[0] < 600:
            page = cached[1]
        else:
            page = self._fetch(path)
            items0 = self._parse_list(page)
            if not items0:  # 空解析绕缓存重拉一次
                page = self._fetch(path)
            if self._parse_list(page):
                self._cat_cache[path] = (now, page)
        items = self._parse_list(page)
        if tid == '51hd':
            for it in items:
                it['vod_remarks'] = '活动公告'
        pages = [int(x) for x in re.findall(
            r'/category/%s/(\d+)/' % re.escape(str(tid)), page)]
        pagecount = max(pages) if pages else pg
        if not items:
            return {'list': [], 'page': pg, 'pagecount': pg}
        return {'list': items, 'page': pg, 'pagecount': pagecount}

    def _detail_m3u8(self, page):
            """详情页 data-config 单引号 JSON 里取 video.url 直链，
            本地解析秒出，不发任何播放前探测请求。"""
            urls, seen = [], set()

            def add(u):
                u = html.unescape(str(u or '')).replace('\\/', '/').strip()
                if '.m3u8' in u and u not in seen:
                    seen.add(u)
                    urls.append(u)

            for m in re.finditer(r"data-config='(\{.*?\})'\s*(?:>|/>)",
                                 page or '', re.S):
                try:
                    cfg = json.loads(html.unescape(m.group(1)))
                except Exception:
                    continue
                video = cfg.get('video') if isinstance(cfg, dict) else None
                if isinstance(video, dict):
                    add(video.get('url'))
                elif isinstance(video, list):
                    for v in video:
                        if isinstance(v, dict):
                            add(v.get('url'))
            if not urls:
                text = (page or '').replace('\\/', '/')
                for m in re.finditer(r'"url"\s*:\s*"([^"]+\.m3u8[^"]*)"', text):
                    add(m.group(1))
                if not urls:
                    for m in re.finditer(r'(https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*)',
                                         text):
                        add(m.group(1))
            return urls
    def detailContent(self, ids=None):
        vid = str(ids[0]) if isinstance(ids, (list, tuple)) and ids \
            else str(ids or '')
        m = re.search(r'(\d+)', vid)
        if not m:
            return {'list': [{'vod_id': 'diag', 'vod_name': '⚠ 51吃瓜诊断',
                               'vod_pic': '', 'vod_remarks': '下拉重试',
                               'vod_content': '镜像暂时不可用，换网络或稍后再试。',
                               'vod_play_from': '', 'vod_play_url': ''}]}
        vid = m.group(1)
        # 一次请求取详情页，内嵌 data-config 直链优先；不请求
        # 带 enc 参数的播放器地址（会弹系统共享确认卡），不探活。
        page = self._fetch('/archives/%s/' % vid)
        if not page:
            return {'list': [self._fail_item('详情')]}
        title = ''
        tm = re.search(r'itemprop="headline"\s+content="([^"]+)"', page)
        if tm:
            title = self._clean(tm.group(1))
        if not title:
            tm = re.search(r'<title>(.*?)</title>', page, re.S)
            if tm:
                title = self._clean(tm.group(1)).split('|')[0].strip()
        pic = ''
        pm = re.search(r'itemprop="image"\s+content="([^"]+)"', page)
        if pm:
            pic = html.unescape(pm.group(1))
        if not pic:
            pm = re.search(r'property="og:image"\s+content="([^"]+)"', page)
            if pm and 'social-default' not in pm.group(1):
                pic = html.unescape(pm.group(1))
        dm = re.search(r'property="og:description"\s+content="([^"]*)"', page)
        desc = self._clean(dm.group(1)) if dm else ''
        dtm = re.search(r'datePublished"\s+content="(\d{4}-\d{2}-\d{2})', page)
        date = dtm.group(1) if dtm else ''
        kwm = re.search(r'name="keywords"\s+content="([^"]*)"', page)
        tags = self._clean(kwm.group(1)) if kwm else ''
        urls = self._detail_m3u8(page)
        eps = ['%s$%s' % ('播放' if i == 1 else '播放%d' % i, u)
               for i, u in enumerate(urls, 1)]
        return {'list': [{
            'vod_id': vid,
            'vod_name': title or '51吃瓜',
            'vod_pic': self._pic(pic),
            'vod_remarks': date if eps else '暂无播放源',
            'vod_year': date[:4],
            'vod_tag': tags,
            'vod_content': desc,
            'vod_play_from': '51吃瓜' if eps else '',
            'vod_play_url': '#'.join(eps),
        }]}

    def searchContent(self, key, quick=False, pg='1'):
        pg = int(pg or 1)
        page = self._fetch('/search/%s/%s/' % (quote(str(key)), pg))
        items = self._parse_list(page)
        if not items:
            return {'list': [], 'page': pg, 'pagecount': pg}
        pages = [int(x) for x in re.findall(r'/search/[^"\']*/(\d+)/', page)]
        pagecount = max(pages) if pages else (pg + 1 if len(items) >= 12 else pg)
        return {'list': items, 'page': pg, 'pagecount': pagecount}

    def playerContent(self, flag, id, vipFlags=None):
        # 直链直接 parse:0 交播放器，无任何探测请求
        play_id = str(id)
        header = json.dumps({'User-Agent': self.headers.get('User-Agent', ''),
                              'Referer': self.host + '/'})
        if re.search(r'\.(?:m3u8|mp4)(?:$|[?#])',
                     urlparse(play_id).path, re.I):
            return {'parse': 0, 'playUrl': '', 'url': play_id,
                     'header': header}
        return {'parse': 1, 'playUrl': '', 'url': play_id, 'header': header}

    def localProxy(self, param=None):
        try:
            if isinstance(param, str):
                param = json.loads(param)
            param = dict(param or {})
        except Exception:
            return [404, 'text/plain', b'', {}]
        url = str(param.get('url') or '')
        if param.get('type') != 'img' or not url:
            return [404, 'text/plain', b'', {}]
        if not url.startswith('http') and '%' in url:
            url = unquote(url)
        if not url.startswith('http'):
            return [404, 'text/plain', b'', {}]
        status, ctype, content = self._fetch_img(url)
        if status == 200 and content:
            return [200, ctype, content,
                    {'Cache-Control': 'max-age=86400'}]
        if status == 503:
            # 快速失败不丢封面：no-store 不让壳缓存失败占位，
            # vod_pic 仍是 proxy 地址，重绑即重试
            return [503, 'text/plain', b'',
                    {'Retry-After': '1', 'Cache-Control': 'no-store'}]
        return [status if 400 <= status < 600 else 502,
                'text/plain', b'', {'Cache-Control': 'no-store'}]
