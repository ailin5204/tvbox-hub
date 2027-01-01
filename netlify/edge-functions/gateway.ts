// Netlify Edge Function gateway for 琳琳自用·聚合
// Aggregates healthy MacCMS (type-1) upstreams; never proxies video streams.
const UPSTREAMS_URL =
  "https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/state/upstreams.json";
const UA =
  "Mozilla/5.0 (Linux; Android 12; TVBox) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36";

type Up = {
  id?: string;
  key?: string;
  name?: string;
  api: string;
  score?: number;
  latency_ms?: number;
  priority?: number;
};

type CacheRow = { expires: number; data: unknown };
const responseCache = new Map<string, CacheRow>();
let upstreamCache: { expires: number; items: Up[] } = { expires: 0, items: [] };

function b64urlEncode(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64urlDecode(text: string): string {
  const pad = "=".repeat((4 - (text.length % 4)) % 4);
  const bin = atob(text.replace(/-/g, "+").replace(/_/g, "/") + pad);
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

function encodeId(siteKey: string, vodId: unknown): string {
  return "s." + b64urlEncode(siteKey) + "." + b64urlEncode(String(vodId));
}

function decodeId(token: string): [string, string] | null {
  if (!token.startsWith("s.")) return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    return [b64urlDecode(parts[1]), b64urlDecode(parts[2])];
  } catch {
    return null;
  }
}

async function fetchJson(
  url: string,
  timeoutMs: number,
  maxBytes = 2 * 1024 * 1024,
): Promise<{ ok: boolean; status: number; data?: any; elapsed: number; error?: string }> {
  const started = Date.now();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch(url, {
      headers: {
        "User-Agent": UA,
        Accept: "*/*",
        "Accept-Encoding": "identity",
      },
      signal: ctrl.signal,
      redirect: "follow",
    });
    const buf = new Uint8Array(await resp.arrayBuffer());
    const size = Math.min(buf.length, maxBytes);
    const text = new TextDecoder("utf-8").decode(buf.slice(0, size));
    let data: any = undefined;
    try {
      data = JSON.parse(text);
    } catch {
      data = undefined;
    }
    return {
      ok: resp.ok,
      status: resp.status,
      data,
      elapsed: Date.now() - started,
    };
  } catch (e) {
    return {
      ok: false,
      status: 0,
      elapsed: Date.now() - started,
      error: String(e),
    };
  } finally {
    clearTimeout(timer);
  }
}

async function loadUpstreams(): Promise<Up[]> {
  const now = Date.now();
  if (upstreamCache.expires > now && upstreamCache.items.length) {
    return upstreamCache.items;
  }
  const res = await fetchJson(UPSTREAMS_URL, 5000);
  const items = Array.isArray(res.data?.upstreams) ? res.data.upstreams : [];
  const filtered = items
    .filter((u: any) => u && typeof u.api === "string" && u.api.startsWith("http"))
    .sort(
      (a: Up, b: Up) =>
        (b.score || 0) - (a.score || 0) ||
        (a.latency_ms || 99999) - (b.latency_ms || 99999),
    );
  if (filtered.length) {
    upstreamCache = { expires: now + 60_000, items: filtered };
  }
  return filtered;
}

function mergeUrlParams(base: string, params: Record<string, string>): string {
  const u = new URL(base);
  for (const [k, v] of Object.entries(params)) u.searchParams.set(k, v);
  return u.toString();
}

async function raceTimeout<T>(promise: Promise<T>, ms: number, fallback: T): Promise<T> {
  let timer: number | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<T>((resolve) => {
        timer = setTimeout(() => resolve(fallback), ms);
      }),
    ]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

async function queryUpstream(
  up: Up,
  opts: { wd?: string; ids?: string; pg?: number },
  timeoutMs: number,
): Promise<{ ok: boolean; items: any[]; elapsed: number }> {
  const attempts: Record<string, string>[] = [];
  if (opts.ids) {
    attempts.push({ ac: "detail", ids: opts.ids });
    attempts.push({ ac: "videolist", ids: opts.ids });
  } else {
    const base: Record<string, string> = {
      ac: "videolist",
      pg: String(opts.pg || 1),
    };
    if (opts.wd) base.wd = opts.wd;
    attempts.push({ ...base });
    attempts.push({ ...base, ac: "detail" });
  }
  const started = Date.now();
  for (const params of attempts) {
    const url = mergeUrlParams(up.api, params);
    const res = await fetchJson(url, timeoutMs);
    const list = res.data && Array.isArray(res.data.list) ? res.data.list : [];
    if (res.ok && list.length) {
      return {
        ok: true,
        items: list.filter((x: any) => x && typeof x === "object"),
        elapsed: Date.now() - started,
      };
    }
  }
  return { ok: false, items: [], elapsed: Date.now() - started };
}

function normalizeItem(item: any, up: Up, detail: boolean): any | null {
  if (!item || typeof item !== "object") return null;
  if (item.vod_id === undefined || item.vod_id === null || String(item.vod_id) === "")return null;
  const siteKey = String(up.key || up.id || "");
  const out: Record<string, any> = {
    ...item,
    vod_id: encodeId(siteKey, item.vod_id),
    vod_name: item.vod_name ?? "",
    vod_pic: item.vod_pic ?? item.vod_pic_thumb ?? "",
    vod_remarks: item.vod_remarks ?? "",
    vod_year: item.vod_year ?? "",
    type_name: item.type_name ?? "",
  };
  if (detail) {
    out.vod_play_from = item.vod_play_from ?? "";
    out.vod_play_url = item.vod_play_url ?? "";
    return out;
  }
  const keep = [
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
  ];
  const small: Record<string, any> = {};
  for (const k of keep) {
    if (out[k] !== undefined && out[k] !== null) small[k] = out[k];
  }
  return small;
}

async function aggregateList(wd: string, pg: number): Promise<any[]> {
  const ups = await loadUpstreams();
  if (!ups.length) return [];
  const jobs = ups.map((up, idx) =>
    queryUpstream(up, { wd, pg }, 2000)
      .then((res) => ({ idx, up, res }))
      .catch(() => ({ idx, up, res: { ok: false, items: [], elapsed: 0 } }))
  );
  const settled: any[] = await raceTimeout(Promise.all(jobs), 2300, []);
  const collected = (settled as any[])
    .filter((x) => x && x.res && x.res.ok && x.res.items.length)
    .sort((a, b) => a.idx - b.idx);
  const merged: any[] = [];
  const seen = new Set<string>();
  for (const row of collected) {
    for (const raw of row.res.items) {
      const item = normalizeItem(raw, row.up, false);
      if (!item) continue;
      const dedupe = `${String(item.vod_name || "").trim().toLowerCase()}|${String(item.vod_year || "")}`;
      if (seen.has(dedupe)) continue;
      seen.add(dedupe);
      merged.push(item);
      if (merged.length >= 30) return merged;
    }
  }
  return merged;
}

async function aggregateDetail(idsParam: string): Promise<any[]> {
  const ups = await loadUpstreams();
  if (!ups.length) return [];
  const byKey = new Map<string, string[]>();
  const rawIds: string[] = [];
  for (const token of idsParam.split(",").map((s) => s.trim()).filter(Boolean)) {
    const dec = decodeId(token);
    if (dec) {
      if (!byKey.has(dec[0])) byKey.set(dec[0], []);
      byKey.get(dec[0])!.push(dec[1]);
    } else {
      rawIds.push(token);
    }
  }
  const upByKey = new Map<string, Up>();
  for (const up of ups) {
    upByKey.set(String(up.key || up.id || ""), up);
    if (up.id) upByKey.set(String(up.id), up);
  }
  const jobs: Promise<{ idx: number; up: Up; items: any[] }>[] = [];
  let idx = 0;
  for (const [key, idList] of byKey.entries()) {
    const up = upByKey.get(key);
    if (up) {
      jobs.push(
        queryUpstream(up, { ids: idList.join(",") }, 4000)
          .then((res) => ({ idx: idx++, up, items: res.ok ? res.items : [] }))
          .catch(() => ({ idx: idx++, up, items: [] })),
      );
    }
  }
  if (rawIds.length) {
    for (const up of ups.slice(0, 6)) {
      jobs.push(
        queryUpstream(up, { ids: rawIds.join(",") }, 4000)
          .then((res) => ({ idx: idx++, up, items: res.ok ? res.items : [] }))
          .catch(() => ({ idx: idx++, up, items: [] })),
      );
    }
  }
  if (!jobs.length) return [];
  const settled = await raceTimeout(Promise.all(jobs), 5500, []);
  const out: any[] = [];
  const seen = new Set<string>();
  for (const row of (settled as any[]).sort((a, b) => a.idx - b.idx)) {
    for (const raw of row.items) {
      const item = normalizeItem(raw, row.up, true);
      if (!item || seen.has(item.vod_id)) continue;
      seen.add(item.vod_id);
      out.push(item);
    }
  }
  return out;
}

function macResponse(items: any[], page: number, cacheable: boolean): Response {
  const body = JSON.stringify({
    code: 1,
    msg: "数据列表",
    page,
    pagecount: 1,
    limit: String(items.length),
    total: items.length,
    list: items,
  });
  return new Response(body, {
    status: 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
      "Cache-Control": cacheable
        ? "public, s-maxage=120, stale-while-revalidate=300"
        : "no-store",
    },
  });
}

// Shared helpers for named PY source adapters
const enc = new TextEncoder();
function md5Hex(str) {
  const S = [7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,
             5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,
             4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,
             6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21];
  const K = new Uint32Array(64);
  for (let i=0;i<64;i++) K[i] = Math.floor(Math.abs(Math.sin(i+1)) * 0x100000000) >>> 0;
  const bytes = enc.encode(str);
  const bitLen = bytes.length * 8;
  const padLen = ((56 - (bytes.length + 1) % 64) + 64) % 64;
  const buf = new Uint8Array(bytes.length + 1 + padLen + 8);
  buf.set(bytes); buf[bytes.length] = 0x80;
  const dv = new DataView(buf.buffer);
  dv.setUint32(buf.length - 8, bitLen >>> 0, true);
  dv.setUint32(buf.length - 4, Math.floor(bitLen / 0x100000000) >>> 0, true);
  let a0 = 0x67452301, b0 = 0xefcdab89, c0 = 0x98badcfe, d0 = 0x10325476;
  const rol = (x, c) => ((x << c) | (x >>> (32 - c))) >>> 0;
  for (let off = 0; off < buf.length; off += 64) {
    const M = new Uint32Array(16);
    for (let i=0;i<16;i++) M[i] = dv.getUint32(off + i*4, true);
    let A=a0, B=b0, C=c0, D=d0;
    for (let i=0;i<64;i++) {
      let F, g;
      if (i < 16) { F = (B & C) | (~B & D); g = i; }
      else if (i < 32) { F = (D & B) | (~D & C); g = (5*i + 1) % 16; }
      else if (i < 48) { F = B ^ C ^ D; g = (3*i + 5) % 16; }
      else { F = C ^ (B | ~D); g = (7*i) % 16; }
      F = (F + A + K[i] + M[g]) >>> 0;
      A = D; D = C; C = B;
      B = (B + rol(F, S[i])) >>> 0;
    }
    a0 = (a0 + A) >>> 0; b0 = (b0 + B) >>> 0; c0 = (c0 + C) >>> 0; d0 = (d0 + D) >>> 0;
  }
  const out = new Uint8Array(16); const odv = new DataView(out.buffer);
  odv.setUint32(0, a0, true); odv.setUint32(4, b0, true); odv.setUint32(8, c0, true); odv.setUint32(12, d0, true);
  return [...out].map(b => b.toString(16).padStart(2, '0')).join('');
}
async function sha1Hex(str) {
  const h = await crypto.subtle.digest('SHA-1', enc.encode(str));
  return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, '0')).join('');
}
const BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; ) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.61 Chrome/126.0.6478.61 Not/A)Brand/8  Safari/537.36';
const PUBLIC = 'https://tvbox-hub.netlify.app';

function decodeEntities(s) {
  return String(s || '').replace(/&amp;/g,'&').replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&quot;/g,'"').replace(/&#39;|&#x27;/g,"'");
}

// ---------- 文才 ----------
const WC_HOST = 'https://www.jiabaide.cn';
const WC_KEY = 'cb808529bae6b6be45ecfab29a4889bc';
async function wcCall(path, params) {
  const t = String(Date.now());
  const signed = { ...params, key: WC_KEY, t };
  const signStr = Object.entries(signed).map(([k,v]) => `${k}=${v}`).join('&');
  const sign = await sha1Hex(md5Hex(signStr));
  const qs = Object.entries(params).map(([k,v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`).join('&');
  for (let attempt = 0; attempt < 2; attempt++) {
    const r = await fetch(WC_HOST + path + '?' + qs, { headers: {
      'User-Agent': BROWSER_UA, 'Accept': 'application/json, text/plain, */*',
      'sign': sign, 't': t, 'deviceid': crypto.randomUUID(),
    }});
    const text = await r.text();
    try { return JSON.parse(text); } catch { if (attempt === 1) return {}; }
    await new Promise(r => setTimeout(r, 250));
  }
  return {};
}
async function wcSearch(kw) {
  const j = await wcCall('/api/mw-movie/anonymous/video/searchByWord', { keyword: kw, pageNum: 1, pageSize: 8, sourceCode: 1 });
  const list = ((j.data || {}).result || {}).list || [];
  const top = list.slice(0, 4);
  const out = await Promise.all(top.map(async (it) => {
    try {
      const d = await wcCall('/api/mw-movie/anonymous/video/detail', { id: it.vodId });
      const dd = d.data || {};
      const eps = dd.episodeList || [];
      const epUrls = eps.map((e, idx) => {
        const name = String(e.name || `第${idx+1}集`).replace(/[$#]/g, ' ');
        return `${name}$${PUBLIC}/spider-play?site=wencai&id=${encodeURIComponent(it.vodId)}&nid=${encodeURIComponent(e.nid)}&ext=.m3u8`;
      });
      return {
        vod_id: String(it.vodId), vod_name: it.vodName || '', vod_pic: it.vodPic || '',
        vod_remarks: it.vodRemarks || '', vod_year: String(it.vodYear || ''), vod_area: it.vodArea || '',
        vod_actor: it.vodActor || '', vod_director: it.vodDirector || '',
        type_name: dd.typeName || '', vod_content: dd.vodContent || '',
        vod_play_from: '文才影视', vod_play_url: epUrls.join('#') || `正片$${PUBLIC}/spider-play?site=wencai&id=${it.vodId}&nid=0&ext=.m3u8`,
      };
    } catch { return null; }
  }));
  return out.filter(Boolean);
}
async function wcPlay(id, nid) {
  const j = await wcCall('/api/mw-movie/anonymous/v2/video/episode/url', { clientType: 1, id, nid });
  const arr = (j.data || {}).list || [];
  let best = '';
  let score = -1;
  for (const x of arr) {
    const u = String(x.url || '');
    if (!u) continue;
    const n = parseInt(String(x.resolution || '0').replace(/\D/g,'') || '0', 10);
    if (n >= score) { score = n; best = u; }
  }
  return best;
}

// ---------- 厂长 ----------
const CZ_HOST = 'https://www.hebeigoogle.com';
const CZ_HEADERS = { 'User-Agent': BROWSER_UA, 'Referer': CZ_HOST + '/' };
function czTitle(html) {
  let m = /property=["']og:title["'][^>]*content=["']([^"']+)["']/i.exec(html) || /content=["']([^"']+)["'][^>]*property=["']og:title["']/i.exec(html);
  let t = m ? decodeEntities(m[1]) : '';
  const mm = /《(.+?)》/.exec(t);
  return mm ? mm[1] : t.replace(/[-—].*$/, '').trim();
}
async function czSearch(kw) {
  const url = CZ_HOST + '/igoso/-------------.html?wd=' + encodeURIComponent(kw);
  const r = await fetch(url, { headers: CZ_HEADERS });
  const html = await r.text();
  const items = [];
  const re = /data-json='([^']+)'/g; let m;
  while ((m = re.exec(html)) && items.length < 8) {
    try {
      const o = JSON.parse(decodeEntities(m[1]));
      const id = String(o.id || (o.link || '').match(/(\d+)/)?.[1] || '');
      if (!id) continue;
      items.push({ id, name: o.name || '', pic: o.pic ? (o.pic.startsWith('http') ? o.pic : CZ_HOST + o.pic) : '', score: o.score || '' });
    } catch {}
  }
  const top = items.slice(0, 4);
  const out = await Promise.all(top.map(async (it) => {
    try {
      const dr = await fetch(`${CZ_HOST}/igojs/${it.id}.html`, { headers: CZ_HEADERS });
      const dh = await dr.text();
      const title = czTitle(dh) || it.name;
      const picM = /property=["']og:image["'][^>]*content=["']([^"']+)["']/i.exec(dh);
      const pic = picM ? picM[1] : it.pic;
      const descM = /name=["']description["'][^>]*content=["']([^"']+)["']/i.exec(dh);
      const desc = descM ? decodeEntities(descM[1]) : '';
      const eps = []; const seen = new Set();
      const are = /<a[^>]+href=["'](\/igokj\/[^"']+)["'][^>]*>([\s\S]*?)<\/a>/g; let am;
      while ((am = are.exec(dh))) {
        const href = am[1];
        let text = am[2].replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
        if (!text || seen.has(href)) continue;
        seen.add(href);
        eps.push({ href, text });
        if (eps.length >= 200) break;
      }
      const playUrl = eps.map(e => `${e.text.replace(/[$#]/g,' ')}$https://tvbox-hub.netlify.app/spider-play?site=changzhang&p=${encodeURIComponent(e.href)}&ext=.m3u8`).join('#');
      return {
        vod_id: it.id, vod_name: title, vod_pic: pic, vod_remarks: '', vod_year: '',
        vod_area: '', vod_actor: '', vod_director: '', type_name: '', vod_content: desc,
        vod_play_from: '厂长影视', vod_play_url: playUrl || `正片$https://tvbox-hub.netlify.app/spider-play?site=changzhang&p=${encodeURIComponent('/igojs/'+it.id+'.html')}&ext=.m3u8`,
      };
    } catch { return null; }
  }));
  return out.filter(Boolean);
}
async function czPlay(p) {
  const url = p.startsWith('http') ? p : CZ_HOST + p;
  const r = await fetch(url, { headers: CZ_HEADERS });
  const text = await r.text();
  let m = /var\s+player_aaaa\s*=\s*(\{[\s\S]*?\})\s*<\/script>/.exec(text);
  if (m) {
    try {
      const o = JSON.parse(m[1]);
      let u = String(o.url || '').replace(/\\\//g, '/');
      try { u = decodeURIComponent(u); } catch {}
      if (u) return u;
    } catch {}
  }
  m = /https?:\/\/[^"']+?\.(?:m3u8|mp4)[^"']*/.exec(text);
  return m ? m[0].replace(/\\\//g, '/') : '';
}

// ---------- 瓜子 ----------
const GZ_HOSTS = ['https://sdapi.cfxyr5z.com/Pc', 'https://api.bp7kprw.com/Pc', 'https://api.yamkxn4.com/Pc'];
const GZ_UA = 'Dart/3.11 (dart:io)';
let gzAuth = null;
function gzHeaders(withToken = true) {
  const h = { 'content-type': 'application/json', 'app-ver': '1.0.5.0', 'api-ver': '1.0.5.0', 'code': 'QZ001', 'User-Agent': GZ_UA };
  if (withToken && gzAuth && gzAuth.token) h['token'] = gzAuth.token;
  return h;
}
async function gzPost(host, path, body, withToken = true) {
  const r = await fetch(host + path, { method: 'POST', headers: gzHeaders(withToken), body: JSON.stringify(body) });
  return await r.json();
}
async function gzLogin() {
  if (gzAuth && gzAuth.token) return gzAuth;
  const uid = crypto.randomUUID().replace(/-/g, '').slice(0, 16);
  for (const host of GZ_HOSTS) {
    try {
      let j = await gzPost(host, '/Authentication/Device/signIn', { phone_type: 12, uid }, false);
      if (!(j.code === 200 && j.data && j.data.token)) {
        j = await gzPost(host, '/Authentication/Device/signUp', { phone_type: 12, uid }, false);
      }
      if (j.code === 200 && j.data && j.data.token) {
        gzAuth = { host, token: j.data.token, uid };
        return gzAuth;
      }
    } catch {}
  }
  throw new Error('guazi login failed');
}
async function gzCall(path, body) {
  const a = await gzLogin();
  let j = await gzPost(a.host, path, body, true);
  if (j.code === 401 || String(j.msg || '').includes('请先登录')) {
    gzAuth = null; const b = await gzLogin(); j = await gzPost(b.host, path, body, true);
  }
  return j;
}
function gzFixPic(u) {
  u = String(u || '').trim();
  if (u.startsWith('//')) u = 'https:' + u;
  u = u.replace(/^http:/, 'https:');
  if (u.includes('images.jjawa.com/')) {
    const rest = u.split('images.jjawa.com/')[1];
    return rest.startsWith('admin/') ? 'https://img.ms39pn.com/cdn-cgi/image/quality=80,height=261/' + rest : 'https://img2.ms39pn.com/' + rest;
  }
  if (u.includes('images.67c6c7a.com/')) return 'https://img2.ms39pn.com/' + u.split('images.67c6c7a.com/')[1];
  return u;
}
async function gzSearch(kw) {
  const j = await gzCall('/Search/GetConditionList', { keywords: kw, area: '', year: '', column: '', sort: '', lang: '', class: '', page: 1, pageSize: 20 });
  const list = ((j.data || {}).list || []).slice(0, 6);
  const out = await Promise.all(list.map(async (it) => {
    try {
      if (!it.vod_id) return null;
      const pl = await gzCall('/Resource/GetOnePlayList', { vod_id: String(it.vod_id), pageSize: 4000, page: 1 });
      const urls = ((pl.data || {}).urls || []).slice(0, 200);
      const eps = [];
      for (let i=0; i<urls.length; i++) {
        const u = urls[i];
        if (!u || !u.url) continue;
        const name = String(u.name || `第${i+1}集`).replace(/[$#]/g, ' ');
        eps.push(`${name}$${u.url}`);
      }
      return {
        vod_id: String(it.vod_id), vod_name: String(it.vod_name || '').replace(/[\u{1F000}-\u{1FAFF}\u2600-\u27BF]+.*$/u, '').trim() || it.vod_name || '',
        vod_pic: gzFixPic(it.vod_pic || ''), vod_remarks: String(it.vod_continu || it.new_continue || it.vod_remarks || ''),
        vod_year: String(it.vod_year || ''), vod_area: String(it.vod_area || ''),
        vod_actor: String(it.vod_actor || ''), vod_director: String(it.vod_directed || it.vod_director || ''),
        type_name: '', vod_content: String(it.vod_use_content || it.vod_content || ''),
        vod_play_from: '瓜子影视', vod_play_url: eps.join('#') || `正片$${PUBLIC}/spider-play?site=guazi&vod_id=${it.vod_id}&ext=.m3u8`,
      };
    } catch { return null; }
  }));
  return out.filter(Boolean);
}
async function gzPlay(vurlId) {
  const j = await gzCall('/Resource/vurlDetail', { vurl_id: parseInt(vurlId, 10) || 0 });
  const arr = j.data || [];
  const best = arr.map(x => ({ u: String(x.url || ''), r: parseInt(String(x.resolution || '0').replace(/\D/g,'') || '0', 10) })).filter(x => x.u).sort((a,b)=>b.r-a.r)[0];
  return best ? best.u : '';
}


// ---------- named PY source adapters (Netlify edge) ----------
async function spiderSearch(site: string, kw: string): Promise<any[]> {
  if (!kw) return [];
  try {
    if (site === "guazi") return await gzSearch(kw);
    if (site === "wencai") return await wcSearch(kw);
    if (site === "changzhang" || site === "cz") return await czSearch(kw);
  } catch (e) {
    return [];
  }
  return [];
}
async function spiderPlay(url: URL): Promise<Response> {
  const site = (url.searchParams.get("site") || "").toLowerCase();
  let dest = "";
  try {
    if (site === "wencai") dest = await wcPlay(url.searchParams.get("id") || "", url.searchParams.get("nid") || "");
    else if (site === "changzhang" || site === "cz") dest = await czPlay(url.searchParams.get("p") || "");
    else if (site === "guazi") dest = await gzPlay(url.searchParams.get("vurl_id") || url.searchParams.get("vod_id") || "");
  } catch {}
  if (!dest) return new Response(JSON.stringify({ code: 0, msg: "play resolve failed" }), { status: 404, headers: { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" } });
  return new Response(null, { status: 302, headers: { "Location": dest, "Access-Control-Allow-Origin": "*", "Cache-Control": "no-store" } });
}

async function handle(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response(null, {
      status: 204,
      headers: {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "*",
      },
    });
  }
  const url = new URL(req.url);
  const path = url.pathname;

  if (path === "/private.json" || path === "/library.json" || path === "/tvbox.json") {
    const file = path.slice(1);
    const r = await fetch(
      "https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/" + file,
      { headers: { "User-Agent": UA } },
    );
    return new Response(await r.text(), {
      status: r.status,
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "public, max-age=300",
      },
    });
  }
  if (path === "/" || path === "/healthz") {
    const ups = await loadUpstreams();
    return new Response(
      JSON.stringify({
        ok: true,
        service: "linlin-tvbox-gateway",
        runtime: "netlify-edge",
        upstreams: ups.length,
        top: ups.slice(0, 5).map((u) => u.name),
        time: Math.floor(Date.now() / 1000),
      }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "Access-Control-Allow-Origin": "*",
          "Cache-Control": "no-store",
        },
      },
    );
  }

  if (path === "/watch-api") {
    const api = url.searchParams.get("api") || "";
    const q = url.searchParams.get("q") || "";
    let target: URL;
    try { target = new URL(api); } catch { return new Response(JSON.stringify({ code: 0, msg: "bad api", list: [] }), { status: 400, headers: { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" } }); }
    const allowed = new Set([
      "tvbox-hub.netlify.app",
      "360zy.com", "api.1080zyku.com", "api.apibdzy.com", "api.ffzyapi.com", "api.guangsuapi.com",
      "api.juliang.live", "api.ukuapi88.com", "api.wujinapi.com", "api.wujinapi.me", "api.wujinapi.cc",
      "api.yyzy-tv.vip", "api.zuidapi.com", "app.bfzyapi.com", "bfzy2.tv", "bfzyapi.com",
      "caiji.dyttzyapi.com", "caiji.moduapi.cc", "cdn.dzzyapi.com", "cj.rycjapi.com", "cj.lziapi.com",
      "ikunzy.net", "ikunzyapi.com", "ikzy1.com", "iqiyizyapi.com", "jszyapi.com", "taopianapi.com",
      "www.huyaapi.com", "hhzyapi.com", "www.hongniuzy2.com", "www.hongniuzy3.com", "jinyingzy.com",
      "jyzyapi.com", "api.niuniuzy.me", "tyyszy.com", "sdzyapi.com", "lovedan.net", "api.yparse.com"
    ]);
    if (!allowed.has(target.hostname)) {
      return new Response(JSON.stringify({ code: 0, msg: "host not allowed", list: [] }), { status: 403, headers: { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" } });
    }
    // q carries the original collection-site query string (ac=detail&wd=...).
    try {
      const qs = new URLSearchParams(q);
      for (const [k, v] of qs) target.searchParams.set(k, v);
    } catch {}
    for (const [k, v] of url.searchParams) {
      if (k === "api" || k === "q") continue;
      target.searchParams.set(k, v);
    }
    if (!target.searchParams.has("ac")) target.searchParams.set("ac", "detail");
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 15000);
    try {
      const r = await fetch(target.toString(), { headers: { "User-Agent": UA, "Accept": "application/json,text/plain,*/*" }, signal: ctrl.signal, redirect: "follow" });
      const text = await r.text();
      return new Response(text, { status: r.status, headers: { "Content-Type": r.headers.get("content-type") || "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*", "Cache-Control": "public, max-age=60" } });
    } catch {
      return new Response(JSON.stringify({ code: 0, msg: "upstream fetch failed", list: [] }), { status: 502, headers: { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" } });
    } finally { clearTimeout(timer); }
  }

  if (path === "/spider-api" || path.startsWith("/spider-api/")) {
    const site = (url.searchParams.get("site") || url.pathname.split("/").pop() || "").toLowerCase();
    const kw = url.searchParams.get("wd") || url.searchParams.get("q") || "";
    let pg = 1;
    try { pg = Math.max(1, parseInt(url.searchParams.get("pg") || "1", 10) || 1); } catch { pg = 1; }
    const items = await spiderSearch(site, kw);
    return macResponse(items, pg, true);
  }
  if (path === "/spider-play" || path.startsWith("/spider-play/")) {
    return await spiderPlay(url);
  }

  if (path.startsWith("/api.php/provide/vod") || path === "/api") {
    const ac = (url.searchParams.get("ac") || "list").toLowerCase();
    const wd = url.searchParams.get("wd") || "";
    const ids = url.searchParams.get("ids") || "";
    let pg = 1;
    try {
      pg = Math.max(1, parseInt(url.searchParams.get("pg") || "1", 10) || 1);
    } catch {
      pg = 1;
    }
    const cacheKey = `${ac}|${wd}|${ids}|${pg}`;
    const hit = responseCache.get(cacheKey);
    if (hit && hit.expires > Date.now()) {
      const resp = macResponse(hit.data as any[], pg, true);
      resp.headers.set("X-Cache", "HIT");
      return resp;
    }
    let items: any[];
    if (ids) {
      items = await aggregateDetail(ids);
    } else {
      items = await aggregateList(wd, pg);
    }
    if (items.length) {
      responseCache.set(cacheKey, { expires: Date.now() + (ids ? 600_000 : 120_000), data: items });
    }
    if (responseCache.size > 500) {
      const first = responseCache.keys().next().value;
      if (first) responseCache.delete(first);
    }
    const resp = macResponse(items, pg, Boolean(wd || ids));
    resp.headers.set("X-Cache", "MISS");
    return resp;
  }

  return new Response(JSON.stringify({ code: 0, msg: "not found", path }), {
    status: 404,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
    },
  });
}

export default handle;
