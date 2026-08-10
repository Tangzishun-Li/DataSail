# DataSail 版本发布与更新检查（O1）

> 目标：用户能看见自己跑的版本（顶部导航「关于」弹窗），并能一键「检查更新」。
> 本流程**不依赖 GitHub CI**，全手工/脚本发布，自托管静态目录承载更新元数据与安装包。

## 1. 版本号约定（单一来源）

| 位置 | 文件 | 说明 |
| --- | --- | --- |
| **运行时版本（唯一来源）** | `backend/app/config.py` 的 `APP_VERSION` | 前端「关于」弹窗、`GET /api/meta`、FastAPI `/docs` 均从这里读 |
| 前端构建版本 | `frontend/package.json` 的 `version` | vite 编译期注入 `__APP_VERSION__`，仅展示，不参与更新判断 |
| 桌面包版本 | `desktop/src-tauri/tauri.conf.json` / `Cargo.toml` / `desktop/package.json` | Tauri 打包产物版本 |

发新版时：**先改 `APP_VERSION`**（用户可见版本），其余三处同步对齐（保持 `x.y.z` 一致）。

## 2. 更新检查原理

- `GET /api/meta`（公开）：返回 `{name, version, environment}`。
- `GET /api/meta/updates`（公开）：
  - 配置了 `DATASAIL_UPDATE_URL`：用 httpx GET 该 URL（超时 3s），按 URL 形态解析后返回；
    上游不可达/非 2xx/格式非法 → 502。
  - 未配置：返回 501 `未配置更新源（UPDATE_URL）`，前端提示「未配置更新源」。

**更新源两种格式（按 URL 自动识别）：**

1. **自托管 JSON**（任意 URL，`latest_version` 必填；`notes` / `release_notes` / `download_url` 可选透传）：

   ```json
   {
     "latest_version": "0.3.0",
     "notes": "旧字段（兼容）",
     "release_notes": "更新说明：新增 XX 功能；修复 YY 问题",
     "download_url": "https://your-host.example.com/datasail/DataSail-0.3.0.dmg"
   }
   ```

2. **GitHub Releases API**（`https://api.github.com/repos/{owner}/{repo}/releases/latest`，按 URL 自动识别）：
   自动解析 `tag_name` → `latest_version`、`body` → `release_notes`、
   `assets` 里优先安装包（`.dmg/.exe/.msi/.appimage/.deb/.rpm`）的 `browser_download_url` → `download_url`；
   无匹配 asset 时回退第一个可下载 asset，仍无则不带 `download_url`。

- 前端「关于」弹窗点「检查更新」：
  - `latest_version > 当前版本` → **「发现新版本」弹窗**：展示新版本号 / 当前版本 / 更新说明摘要 /
    「前往下载」按钮；点「前往下载」在 Tauri 桌面端用 `shell open` 打开系统浏览器到 `download_url`
    （需 `tauri-plugin-shell`，权限见 `desktop/src-tauri/capabilities/default.json` 的 `shell:allow-open`），
    Web 端降级 `window.open`（被拦截则复制链接到剪贴板）；
    更新源未提供 `download_url` 时按钮位置显示「发布渠道暂未提供下载链接」。
  - 否则提示「已是最新」；501 → 提示「未配置更新源」。

## 3. 发布流程（自托管，不依赖 GitHub CI）

1. **改版本号**：`backend/app/config.py` 的 `APP_VERSION` → 新版本；同步 `frontend/package.json`、`desktop/src-tauri/tauri.conf.json`（含 `Cargo.toml` + `Cargo.lock`、`desktop/package.json`）、`backend/pyproject.toml`。
2. **打包**：
   - Web 端：`frontend` 执行 `npm run build`（产物在 `frontend/dist/`），按现有部署方式（nginx / docker-compose）发布。
   - 桌面端：`desktop` 执行 `npm run build`（Tauri 打包，产物含 .app/.dmg/.exe 等），上传到**自托管静态目录**（如 `https://your-host.example.com/datasail/`）。
3. **更新更新源**：在静态目录放置/更新 `updates.json`（上述格式，`latest_version` 写新版本号）。
4. **更新 UPDATE_URL**：后端环境变量 `DATASAIL_UPDATE_URL` 指向该 `updates.json`（如 `https://your-host.example.com/datasail/updates.json`），重启后端生效。未配置则「检查更新」提示「未配置更新源」。
5. **用户侧**：Web 用户打开顶部导航「关于」→「检查更新」；发现新版本时弹窗展示更新说明，
   点「前往下载」一键打开下载链接（桌面端走系统浏览器，Web 端新窗口/复制链接）。

## 4. 桌面端 Tauri updater（预留，暂未启用）

`desktop/src-tauri/tauri.conf.json` 已**预留** `plugins.updater` 字段（`active: false`），说明后续若要接入 Tauri 官方自动更新：

- 需引入 `tauri-plugin-updater` 依赖（Rust + JS 两侧），并在 `plugins.updater` 中填写：
  - `endpoints`：指向自托管静态目录的更新清单 URL（Tauri v2 格式，需签名文件 `.sig` 与 `latest.json`）；
  - `pubkey`：打包签名私钥对应的**公钥**（`tauri signer generate` 生成密钥对）；
  - `active: true`。
- 更新清单与安装包同样放在**自托管静态目录**（不依赖 GitHub Releases）。
- 当前 O1 阶段只做「检查更新」提示，**不做自动下载安装**（保持中等体量）。

> 注意：`tauri.conf.json` 是严格 JSON（本项目未启用 JSON5 解析），不能写注释；所有说明见本文档。
