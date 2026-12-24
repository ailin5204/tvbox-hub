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
