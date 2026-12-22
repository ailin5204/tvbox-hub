# 琳琳自用 · 自动更新 TVBox 源

自维护 TVBox 配置源：自动发现多源、定时测速、自动剔除失效源、候选源自动切换、构建失败自动回滚。

## 工作方式

```
feeds/feeds.json  →  discover.py  →  sources/auto/sites.json
                                         ↓
                                  check.py  →  state/health.json
                                         ↓
                                  build.py  →  dist/tvbox.json
                                                 dist/tvbox-lite.json
                                                 dist/health.json
                                                 dist/report.md
```

- `sources/auto/sites.json`：自动抓取的候选源，按站点去重合并
- `sources/manual/*.json`：手工置顶/长期保留的源
- `config/base.json`：解析、直播、规则、广告过滤等静态配置
- `state/feeds.json`：各上游配置源可用性和启用中的 spider
- `state/health.json`：每个源的健康与测速结果
- `state/upstreams.json`：可供网关聚合的可用 API 源
- `dist/tvbox.json`：完整订阅
- `dist/tvbox-lite.json`：精简订阅
- `dist/tvbox-ios.json`：iPhone/iPad 兼容版（仅保留标准 MacCMS API 源，不含 Java spider；主配置已排除直连 API，此兼容版保留必要直连）
- `dist/tvbox-4k.json`：4K/原盘/Emby/蓝光专版（网关 + 4K 类 spider 站点）
- `dist/tvbox-tv.json`：海信/老电视兼容版（去掉 4K 高码率站点，spider 走 Netlify）
- `dist/tvbox-mobile.json`：手机极简兼容版（只有 sites + warningText，无 spider/parses；保留必要直连兼容源）
- `dist/tvbox-multi.json`：多仓入口（快速启动 / 标准版 / 4K精选）
- `dist/tvbox-fast.json`：快速启动版（10 个优质爬虫站点，不含直连 API）
- `dist/tvbox-speed.json`：极速版（少量最快的爬虫站点 + Python 源，不含直连 API）
- `assets/spiders/`：按 MD5 镜像的 spider jar，避免第三方链接失效

## 自动修复策略

1. 多上游 feed 自动抓取并去重，同站多 feed 自动作为 fallback
2. 每 30 分钟检测搜索、详情、播放地址；记录延迟和下载速度
3. 主源失败自动尝试 fallback，成功则标记 `healed` 并写入配置
4. 当前 spider 源整体失效时自动切换下一个可用 feed 的 spider 配置
5. 新配置站点数量跌破阈值时拒绝发布，保留上一份可用 `dist/tvbox.json`
6. 每次构建保存快照到 `state/snapshots/`

## 本地运行

```bash
cd tvbox-hub
python3 scripts/discover.py
python3 scripts/check.py
python3 scripts/mirror_spider.py
python3 scripts/build.py
```

## 启动聚合网关

```bash
python3 server/gateway.py --host 0.0.0.0 --port 18140
```

网关接口（MacCMS 格式，TVBox `type=1` 可直接用）：

```
http://<host>:18140/api.php/provide/vod/?ac=videolist&wd=斗罗&pg=1
http://<host>:18140/api.php/provide/vod/?ac=detail&ids=...
```

把网关公网地址配到 `config/settings.json` 的 `gateway.public_url`，`build.py` 会自动把聚合站加进订阅第一位。

当前固定公网网关（Netlify Edge Function）：

```
https://tvbox-hub.netlify.app/api.php/provide/vod/
```

`build.py` 发布前会请求 `/healthz`，网关不可达时自动跳过，不会把坏地址写进订阅。

## 配置订阅地址

本仓库已绑定到 GitHub `ailin5204/tvbox-hub`，配置如下：

```json
"repo_raw_base": "https://raw.githubusercontent.com/ailin5204/tvbox-hub/main",
"spider_base_url": "https://cdn.jsdelivr.net/gh/ailin5204/tvbox-hub@main"
```

TVBox 填：

```
https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/tvbox.json
```

或国内更快可用 jsDelivr：

```
https://cdn.jsdelivr.net/gh/ailin5204/tvbox-hub@main/dist/tvbox.json
```

## 定时任务

- GitHub 仓库：`.github/workflows/update.yml`，每 30 分钟自动执行
- 沙盒服务器：`deploy/run_cycle.sh` + `deploy/start.sh`（无 systemd，容器重启后需重新执行 `deploy/start.sh`）

## 沙盒预检（不参与发布）

沙盒只跑 10 分钟一次的独立预检，不修改线上 `dist`，也不与 GitHub Actions 抢提交：

```bash
cd /root/dsh/projects/tvbox-hub
bash deploy/start_probe.sh
tail -f logs/probe-daemon.log
cat /root/dsh/projects/tvbox-hub-probe/state/probe_summary.json
```

- 独立目录：`/root/dsh/projects/tvbox-hub-probe`，每轮 `git reset --hard origin/main`，不保留本地改动
- 周期：默认 600 秒，可用 `PROBE_INTERVAL` 覆盖
- 检测项：feed 可用数、健康模块数、完整版/4K/极速版数量、是否误混入直连 API、六个 `quark_fast_*` 站点是否正常
- 停止：`bash deploy/stop_probe.sh`
- 正式发布仍由 GitHub Actions 每 30 分钟执行

## 夸克满速版（六个独立站点）

`assets/py/quark-fast.py` 支持通过 `ext.site` 单独指定站点，主配置里拆成六个独立入口：
`多多·夸克满速`、`花卷·夸克满速`、`木偶·夸克满速`、`玩偶·夸克满速`、`虎斑·夸克满速`、`欧歌·夸克满速`。
每个入口都有各自的分类（电影/剧集/综艺/动漫/纪录片/短剧，玩偶为专属分类）、筛选、搜索和详情。
