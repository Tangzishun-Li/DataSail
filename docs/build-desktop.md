# 多平台桌面构建（DataSail Desktop）

Tauri 2 桌面客户端与 Web 版完全同源前端，支持 macOS / Windows / Linux。

## 平台总览

| 平台 | 产物 | 构建环境 |
|------|------|----------|
| macOS | `.app` / `.dmg` | 本机构建（Apple Silicon / Intel 均可） |
| Windows | `.msi` / `.exe`（NSIS） | 需 Windows 机器或虚拟机 |
| Linux | `.deb` / `.AppImage` / `.rpm` | 需 Linux 机器 |

## 一键脚本（推荐）

```bash
bash scripts/build-desktop.sh   # macOS / Linux
scripts/build-desktop.ps1       # Windows（PowerShell）
bash scripts/build-all.sh       # 桌面端 + Docker 镜像全部构建
```

## 手动构建

```bash
cd desktop
npm install
npm run tauri build    # 发布：构建 tauri.conf.json 配置的所有平台 targets
npm run tauri dev      # 开发模式：自动起 vite dev server + 应用窗口
```

## 快捷脚本

```bash
cd desktop
npm run build:mac      # macOS：.app + .dmg
npm run build:win      # Windows：.msi + .exe（NSIS）
npm run build:linux    # Linux：.deb + .AppImage + .rpm
```

## 各平台前置条件

均需 Rust 工具链（`rustup`/`cargo`）+ Node 22+。

- **macOS**：Xcode Command Line Tools（`xcode-select --install`）
- **Windows**：Microsoft C++ Build Tools（勾选「使用 C++ 的桌面开发」）；不需要 WebKit——Tauri 2 使用系统 WebView2。详细步骤见 [docs/build-windows.md](build-windows.md)
- **Linux**：WebKitGTK 4.1 等依赖（`libwebkit2gtk-4.1-dev` / `libgtk-3-dev` / `librsvg2-dev`），发行版差异见 [docs/build-linux.md](build-linux.md)

## 桌面端启动器

```bash
bash scripts/open-desktop.sh    # macOS / Linux
scripts/open-desktop.ps1        # Windows
```

自动检查后端健康状态，未运行时自动启动，再打开 App。macOS 也可以直接把构建好的 `DataSail.app` 拖到「应用程序」。

## 后端地址解析优先级

1. 环境变量 `DATASAIL_API_BASE`
2. 配置文件 `<app_config_dir>/config.json` 的 `api_base` 字段
3. 默认 `http://127.0.0.1:8000`

## Docker 多架构部署

镜像支持 amd64 / arm64 双架构（NAS 友好），用 [scripts/build-docker.sh](../scripts/build-docker.sh) 本地构建。详见 [docs/build-docker.md](build-docker.md)。

> 本项目不依赖 CI/CD，全部产物由本地脚本构建（规避 Actions 免费额度限流）。
