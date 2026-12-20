# 下次维护提示词（直接复制给我）

```text
继续维护我的 TVBox 源「琳琳自用 自动更新」。

GitHub 仓库：https://github.com/ailin5204/tvbox-hub （main 分支）
沙盒工作目录：ssh sandbox 后进入 /root/dsh/projects/tvbox-hub
固定订阅地址（不要改）：
https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/tvbox.json
精简版：
https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/tvbox-lite.json
iPhone 专用：
https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/tvbox-ios.json
4K 专版：
https://raw.githubusercontent.com/ailin5204/tvbox-hub/main/dist/tvbox-4k.json
固定聚合接口：
https://tvbox-hub.netlify.app/api.php/provide/vod/

要求：
1. 保持上述地址固定不变。
2. 先 git pull --rebase，再检查当前状态。
3. 优先保留 4K、原盘、Emby、蓝光类高质量源，剔除失效或低质量源。
4. 运行：discover.py → check.py → mirror_spider.py → build.py。
5. 构建失败或站点数量骤降时，必须保留上一份可用配置并自动回滚。
6. 检查 dist/tvbox.json、tvbox-lite.json、tvbox-ios.json、tvbox-4k.json 都正常生成。
7. 提交并 push 到 GitHub；GitHub Actions 每 30 分钟自动更新。
8. 如果改了网关，确认 https://tvbox-hub.netlify.app/healthz 正常，并在 push 后验证 Netlify 自动部署成功。
9. 不要重新引入之前已删除的三个旧 Python 源仓库。
```
