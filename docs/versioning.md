# DataSail 版本发布规范（versioning）

本文档定义 DataSail 的版本号规则、单一来源约定与发布流程。
配套文档：[CHANGELOG.md](../CHANGELOG.md)（变更记录）、[docs/update.md](update.md)（更新检查机制，Run16 O1 产出）、[docs/design.md](design.md)（设计文档）。

## 1. 语义化版本三要素

版本号采用 `MAJOR.MINOR.PATCH` 三段式（SemVer）：

| 段 | 何时递增 | 示例 |
|----|----------|------|
| **MAJOR** | 不兼容的接口/行为变更（破坏既有流程、开放端口语义、数据结构） | 1.0.0 → 2.0.0 |
| **MINOR** | 向后兼容的新功能（新增节点、新增页面、新 API 端点） | 0.1.0 → 0.2.0 |
| **PATCH** | 向后兼容的缺陷修复（bug fix，不新增功能） | 0.2.0 → 0.2.1 |

补充约定：

- 0.x 阶段：MINOR 递增即代表一个「迭代批次」（如 0.1.0 = Run7–15 功能集合，0.2.0 = Run16 批次）；
- 1.0.0：首个正式发行版（Run16 存档点，2026-08-10 定档）；此后功能批次按 MINOR 递增（1.1.0 …），缺陷修复按 PATCH 递增；
- 一次发布只允许一个段位递增，禁止跳版本（0.1.0 → 0.3.0）；
- 预发布/内测版可加后缀（如 `0.2.0-beta.1`），正式发布前去掉后缀；
- 每次版本变更必须同步更新 CHANGELOG.md（按 Added / Changed / Fixed 分节记录）。

## 2. 版本号单一来源约定

**后端 `backend/app/config.py` 的 `APP_VERSION` 是全仓库唯一版本事实来源。**

- 改版本只改 `backend/app/config.py` 的 `APP_VERSION` 一处；
- 各端版本展示一律从后端读取，不在多处硬编码：
  - 后端：`GET /api/meta` 返回 `{name, version, environment}`（version 即 APP_VERSION）；
  - 前端「关于」弹窗：从 `/api/meta` 读当前版本，失败显示「未知」；
  - 桌面端（Tauri）：`tauri.conf.json` 的 version 与 APP_VERSION 保持同步（Tauri 打包产物需要独立版本字段，升级时两处一起改，并在 CHANGELOG 注明）；
  - 禁止再出现「backend 0.1.0 / frontend 0.0.0 / tauri 0.1.0」三处散落不一致的情况。

## 3. 发布流程

不依赖 GitHub CI/CD，全程本地完成（与本仓库「不占 CI 配额」的工作约定一致，也是 Run16 O1 确立的更新链路）：

```text
本地打包 → 静态目录 → UPDATE_URL 指向 update.json → 用户端「检查更新」
```

具体步骤：

1. **本地打包**
   - 后端：`backend/` 构建镜像或本地运行包（`docker compose build` 或 uv/venv 直接运行）；
   - 前端：`cd frontend && npm run build`（产物由桌面端 webview 或 Web 部署消费）；
   - 桌面端（可选）：`cd desktop && npm run tauri build` 产出 `DataSail.app` 等安装包。
2. **静态目录发布**
   - 将安装包/镜像上传到自托管的静态目录（NAS / 对象存储 / 任意 Web 服务器均可），目录结构保持稳定（旧版本文件不删除，便于回退）。
3. **配置更新源**
   - 在静态目录放置 `update.json`，内容形如 `{"latest_version": "0.2.0", "notes": "..."}`；
   - 后端环境变量 `UPDATE_URL` 指向该 JSON 的完整 URL（见 `backend/app/config.py` 与 `.env.example`）；
   - 未配置 `UPDATE_URL` 时，`/api/meta/updates` 返回 501「未配置更新源」，属预期行为。
4. **用户端检查更新**
   - 「关于」弹窗 →「检查更新」→ 调 `/api/meta/updates`；
   - 有新版：绿色提示「发现新版本 vX：请到发布渠道获取」；无新版：「已是最新」；
   - 检查失败（网络/超时）：提示检查失败，不阻断使用。

> 详细机制（接口约定、超时、错误码、Tauri updater 预留）见 [docs/update.md](update.md)。

## 4. 每次发版的检查清单

- [ ] `backend/app/config.py` 的 `APP_VERSION` 已递增（唯一改版本入口）；
- [ ] CHANGELOG.md 已按 Added / Changed / Fixed 记录本次变更；
- [ ] 桌面端 `tauri.conf.json` version 与 APP_VERSION 同步（如本次涉及桌面打包）；
- [ ] 本地打包成功（pytest 全绿 + tsc/vite build 通过 + Playwright 冒烟 0 JS error）；
- [ ] 安装包已上传静态目录，`update.json` 已更新，`UPDATE_URL` 指向正确；
- [ ] 用户端「检查更新」实测：新版本提示 / 已是最新 / 未配置更新源 三种路径各验一遍。
