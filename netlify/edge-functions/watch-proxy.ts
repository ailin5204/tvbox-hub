// 星幕影院同源代理：浏览器 -> /watch-api?api=<采集站api>&ac=... -> 采集站
// 只允许 tvbox-ios.json 中 25 个采集站的域名，防止被当开放代理滥用。
const ALLOWED_HOSTS = new Set([
  "360zy.com",
  "api.1080zyku.com",
  "api.apibdzy.com",
  "api.ffzyapi.com",
  "api.guangsuapi.com",
  "api.juliang.live",
  "api.ukuapi88.com",
  "api.wujinapi.com",
  "api.yyzy-tv.vip",
  "api.zuidapi.com",
  "app.bfzyapi.com",
  "bfzy2.tv",
  "bfzyapi.com",
  "caiji.dyttzyapi.com",
  "caiji.moduapi.cc",
  "cdn.dzzyapi.com",
  "cj.rycjapi.com",
  "ikunzy.net",
  "ikunzyapi.com",
  "ikzy1.com",
  "iqiyizyapi.com",
  "jszyapi.com",
  "taopianapi.com",
  "www.huyaapi.com",
]);

const UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1";

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, OPTIONS",
  "access-control-allow-headers": "*",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...CORS },
  });
}

export default async (req: Request): Promise<Response> => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (req.method !== "GET") return json({ code: 0, msg: "method not allowed", list: [] }, 405);

  const url = new URL(req.url);
  const api = url.searchParams.get("api") || "";
  let target: URL;
  try {
    target = new URL(api);
  } catch {
    return json({ code: 0, msg: "bad api", list: [] }, 400);
  }
  if (!ALLOWED_HOSTS.has(target.hostname)) {
    return json({ code: 0, msg: "host not allowed", list: [] }, 403);
  }

  // 把除 api 外的查询参数透传给采集站（ac/wd/ids/t/pg 等）
  for (const [k, v] of url.searchParams) {
    if (k === "api") continue;
    target.searchParams.set(k, v);
  }
  // 采集站默认要 ac=detail 才返回完整数据；调用方没给时补上
  if (!target.searchParams.has("ac")) target.searchParams.set("ac", "detail");

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 15000);
  try {
    const resp = await fetch(target.toString(), {
      headers: { "user-agent": UA, accept: "application/json,text/plain,*/*" },
      signal: ctrl.signal,
      redirect: "follow",
    });
    const text = await resp.text();
    // 原样返回（多为 JSON）；带上 CORS 头，浏览器同源其实不需要，留着兜底
    return new Response(text, {
      status: resp.status,
      headers: {
        "content-type": resp.headers.get("content-type") || "application/json; charset=utf-8",
        "cache-control": "public, max-age=60",
        ...CORS,
      },
    });
  } catch (e) {
    return json({ code: 0, msg: "upstream fetch failed", list: [] }, 502);
  } finally {
    clearTimeout(timer);
  }
};

export const config = { path: "/watch-api" };
