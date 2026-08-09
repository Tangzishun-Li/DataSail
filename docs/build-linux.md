# DataSail 桌面端 Linux 构建指南

Tauri 2 在 Linux 上可打包 **deb / AppImage / rpm** 三种格式。本指南说明在
Debian/Ubuntu、Fedora 上从源码构建桌面端、安装产物与常见问题排查。

> 依赖列表与命令对照 Tauri v2 官方文档（[Prerequisites](https://v2.tauri.app/start/prerequisites/)、
> [RPM](https://v2.tauri.app/distribute/rpm/)）。WebKitGTK 版本要求 4.1。

## 1. 前置条件

- **Rust 工具链**：`curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`（stable 即可）
- **Node.js 22+**：构建 frontend 与调用 tauri CLI（`cd desktop && npm install`）
- **系统依赖**（见下，各发行版包名不同）

### Debian / Ubuntu

```bash
sudo apt update
sudo apt install libwebkit2gtk-4.1-dev build-essential curl wget file libxdo-dev \
  libssl-dev libayatana-appindicator3-dev librsvg2-dev
```

如需打 **rpm** 包，Debian 系额外安装 `rpm`（提供 rpmbuild）：

```bash
sudo apt install rpm
```

### Fedora / RHEL

```bash
sudo dnf check-update
sudo dnf install webkit2gtk4.1-devel openssl-devel curl wget file \
  libappindicator-gtk3-devel librsvg2-devel libxdo-devel
sudo dnf group install "c-development"
```

如需打 **rpm** 包，Fedora 额外安装 `rpm-build`（提供 rpmbuild）：

```bash
sudo dnf install rpm-build
```

## 2. 构建

```bash
cd desktop
npm install
npm run tauri build -- --bundles deb,appimage,rpm
```

> 注意：`--` 是 npm 透传参数的分隔符，缺了会把 `--bundles` 当成 npm 自己的参数。
> 也可以直接 `npx tauri build --bundles deb,appimage,rpm`。

### 产物路径

| 格式 | 路径 |
| --- | --- |
| deb | `desktop/src-tauri/target/release/bundle/deb/*.deb` |
| AppImage | `desktop/src-tauri/target/release/bundle/appimage/*.AppImage` |
| rpm | `desktop/src-tauri/target/release/bundle/rpm/*.rpm` |

## 3. 安装与启动

### deb（Debian/Ubuntu）

```bash
sudo apt install ./desktop/src-tauri/target/release/bundle/deb/*.deb
```

`apt install ./xxx.deb` 会自动补依赖（等价于 dpkg -i + apt -f install）。

### rpm（Fedora/RHEL）

```bash
sudo dnf install desktop/src-tauri/target/release/bundle/rpm/*.rpm
```

### AppImage（免安装，任意发行版）

```bash
chmod +x desktop/src-tauri/target/release/bundle/appimage/*.AppImage
./desktop/src-tauri/target/release/bundle/appimage/*.AppImage
```

安装 deb/rpm 后可从应用菜单启动；也可以直接跑 `bash scripts/open-desktop.sh`
（自动拉起后端 → `xdg-open` 打开产物，支持 macOS/Linux 双平台）。

## 4. 常见问题

### AppImage 报 FUSE 错误

AppImage 默认通过 FUSE 挂载运行，缺 FUSE 时报 `fuse: device not found` 之类错误：

- Ubuntu 22.04 及更早：`sudo apt install libfuse2`
- Ubuntu 24.04+：`sudo apt install libfuse2t64`
- Fedora：`sudo dnf install fuse`

不想装 FUSE 可绕过挂载直接解包运行：

```bash
./DataSail_0.1.0_amd64.AppImage --appimage-extract-and-run
```

### Wayland / X11 环境变量

WebKitGTK 在部分显卡驱动/合成器下出现白屏、黑窗或崩溃时，按需 export 后重跑：

```bash
export WEBKIT_DISABLE_COMPOSITING_MODE=1    # 关闭 WebKitGTK 合成模式（经典白屏修复）
export WEBKIT_DISABLE_DMABUF_RENDERER=1     # NVIDIA / Wayland 下 DMA-BUF 渲染问题
export GDK_BACKEND=x11                      # 强制 X11 后端
export NO_AT_BRIDGE=1                       # 去掉 a11y 告警刷屏
```

### 后端 8000 端口

桌面端默认连接后端 `http://127.0.0.1:8000`（可用环境变量 `DATASAIL_API_BASE` 覆盖）。

- 端口被占用：`lsof -i :8000` 或 `ss -tlnp | grep 8000` 查看占用进程
- 防火墙放行：Debian/Ubuntu `sudo ufw allow 8000/tcp`；Fedora
  `sudo firewall-cmd --permanent --add-port=8000/tcp && sudo firewall-cmd --reload`
- 后端启动日志：`/tmp/datasail-backend.log`（open-desktop.sh 启动时写入）

### 其他

- **glibc 版本**：在较新的系统上构建会抬高二进制要求的 glibc 最低版本，旧系统运行时可能报
  `GLIBC_2.xx not found`。官方建议在打算支持的最老基线系统上构建
  （Ubuntu 22.04 / Debian 12 均自带 libwebkit2gtk-4.1-dev）。
- **Windows**：桌面端 Windows 构建/启动见 `scripts/build-desktop.ps1` /
  `scripts/open-desktop.ps1`。
