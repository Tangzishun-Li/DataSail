# DataSail — Windows 构建与启动指南

面向 Windows 10/11 x64 的桌面端（Tauri 2）构建与安装说明。macOS/Linux 构建见仓库其他文档，本页只讲 Windows。

## 1. 前置条件

在 Windows 机器上准备以下环境（均为一次性安装）：

| 组件 | 版本要求 | 说明 |
|---|---|---|
| Windows 10/11 | x64 | 仅支持 64 位 |
| Rust 工具链 | stable（MSVC target） | `rustup default stable-x86_64-pc-windows-msvc` |
| Visual Studio Build Tools | 2022 | 勾选「使用 C++ 的桌面开发」工作负载（提供 link.exe / MSVC 链接器），仅 Rust MSVC 工具链需要 |
| Node.js | 22+（LTS） | 前端构建使用，`node -v` 确认 |
| npm | 随 Node.js | 前端依赖安装使用 |
| Git | 任意近期版本 | 拉取代码、提交分支 |
| WebView2 Runtime | Win10/11 一般自带 | 老版本 Win10 若缺失，安装器会引导自动下载（见常见问题） |

> **NSIS / WiX 无需手动安装**：`tauri build` 首次构建 Windows 安装包时会自动下载 NSIS（.exe 安装器）与 WiX（.msi）工具，存放在 `%LOCALAPPDATA%\tauri` 下，仅需构建时保持网络可用。若下载缓慢或失败，配置代理后重试即可。

## 2. 构建命令

在仓库根目录执行：

```powershell
cd desktop
npm install
npm run tauri build -- --bundles msi,nsis
```

- `--bundles msi,nsis` 显式指定同时产出 MSI 与 NSIS 两种安装包；只想要 exe 安装器可写 `--bundles nsis`。
- 该参数会**覆盖** `tauri.conf.json` 中 `bundle.targets` 的当前值（目前为 `["app"]`，仅产出裸可执行文件），无需修改配置文件。
- 等价写法：`npx tauri build --bundles msi,nsis`。
- 构建耗时较长（Rust release 编译，首次约 10–30 分钟），请耐心等待，不要中途 Ctrl+C。

## 3. 产物路径

构建完成后，产物位于 `desktop/src-tauri/target/release/`：

| 产物 | 路径 | 用途 |
|---|---|---|
| NSIS 安装器 | `bundle/nsis/DataSail_0.1.0_x64-setup.exe` | **推荐**，双击安装，自动处理 WebView2 引导 |
| MSI 安装包 | `bundle/msi/DataSail_0.1.0_x64.msi` | 企业批量分发 / 组策略安装 |
| 裸可执行文件 | `DataSail.exe` | 免安装直接运行（不创建开始菜单/卸载项） |

NSIS 默认按「当前用户」安装到 `%LOCALAPPDATA%\DataSail\`，安装后开始菜单出现 DataSail 入口。

## 4. 一键启动（open-desktop.ps1）

仓库提供了 Windows 版一键启动脚本 `scripts/open-desktop.ps1`（等价于 macOS/Linux 的 `open-desktop.sh`）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\open-desktop.ps1
```

脚本行为：

1. 检查安装包 `bundle/nsis/DataSail_*_x64-setup.exe`（或 `bundle/msi/DataSail_*.msi`）是否存在，不存在则提示先构建；
2. 健康检查后端 `http://127.0.0.1:8000/api/health`：未运行则用 `backend\.venv\Scripts\python.exe -m uvicorn app.main:app` 启动（Windows 虚拟环境在 `Scripts\` 而非 `bin\`；没有 .venv 时回退 `uv run`），等待最多 15 秒；
3. 已安装 DataSail 则直接启动（登录 admin/admin123）；未安装则自动拉起安装器，装完重跑本脚本即可。

> 后端端口可用环境变量 `DATASAIL_API_BASE` 覆盖（如 `$env:DATASAIL_API_BASE = 'http://127.0.0.1:9000'`），与 open-desktop.sh 行为一致。

> **单实例行为**：DataSail 桌面端内置端口锁（`127.0.0.1:47173`，见 `src-tauri/src/lib.rs` 顶部常量）。重复启动（双击两次/多开）时，第二个实例会打印提示并立即退出，同时尝试唤起已有实例的主窗口（最小化/隐藏时自动恢复），不会出现两个窗口同时编辑互相覆盖的情况。

## 5. Windows 打包配置复核（tauri.conf.json 只读审查结论）

对 `desktop/src-tauri/tauri.conf.json` 的 Windows 打包相关配置复核结果（**只读，未修改**）：

| 检查项 | 结论 |
|---|---|
| `bundle.icon` 含 `icons/icon.ico` | ✅ 已配置，且 `desktop/src-tauri/icons/icon.ico` 文件存在 |
| `productName`（= 安装包/安装目录名） | ✅ `DataSail`，无空格、无特殊字符，NSIS 兼容 |
| `identifier` | ✅ `com.datasail.desktop`，合法反域名格式（Windows MSI/NSIS 安装路径与卸载注册表依赖它） |
| `bundle.targets` | ⚠️ 当前为 `["app"]`，Windows 下仅产出裸 exe；产出安装包需在构建命令加 `--bundles msi,nsis`（或由构建任务后续更新该配置） |
| `bundle.windows` 代码签名 | ⚠️ 未配置签名证书 → 安装包为未签名状态，SmartScreen 会提示「未知发布者」（见常见问题） |
| WebView2 安装模式 | ⚠️ 未显式配置 `webviewInstallMode`，默认 `downloadBootstrapper` → 安装时需联网下载 WebView2 引导程序；离线内网部署需后续改配置或预装 WebView2 |

以上 ⚠️ 项均**不影响**构建与安装，仅记录待后续任务决策，不在本任务修改配置。

## 6. 常见问题

**Q1：构建报 `link.exe` / MSVC 链接器找不到**
Rust MSVC 工具链需要 Visual Studio Build Tools 的「使用 C++ 的桌面开发」工作负载。安装后重新打开终端（让 PATH 生效），确认 `rustup show` 的 default host 为 `x86_64-pc-windows-msvc`。

**Q2：后端端口 8000 被占用**
`open-desktop.ps1` 启动后端失败或桌面端连不上后端时，先查占用：

```powershell
netstat -ano | findstr :8000
tasklist | findstr <上一步查到的 PID>
```

结束占用进程后重跑；或改用 `$env:DATASAIL_API_BASE = 'http://127.0.0.1:<新端口>'` 并自行以该端口启动后端。

**Q3：后端起来了，但桌面端连不上（防火墙）**
Windows 防火墙可能拦截 127.0.0.1 回环之外的访问，或拦截 Python/DataSail 进程。在「Windows 安全中心 → 防火墙和网络保护 → 允许应用通过防火墙」中放行 Python 与 DataSail.exe（专用网络即可）。首次运行 uvicorn/DataSail 时弹出的防火墙授权框请选择「允许访问」。

**Q4：运行安装包提示 SmartScreen「已阻止运行」/「未知发布者」**
安装包未做代码签名。选择「更多信息 → 仍要运行」即可完成安装。正式对外分发前需购买代码签名证书（OV/EV）并在 `tauri.conf.json` 配置 `bundle.windows.certificateThumbprint` 等签名参数。

**Q5：NSIS / WiX 下载失败或极慢**
`tauri build` 首次需要联网下载打包工具。失败后直接重跑构建命令即可断点续下；公司网络建议先配置 npm/系统代理再重试。

**Q6：安装后提示缺少 WebView2 Runtime**
Windows 10 早期版本 / 精简系统可能没有 WebView2。NSIS 安装器默认会联网引导安装；离线环境请预先在目标机安装 WebView2 Runtime（Evergreen 版，微软官网下载）。

**Q7：脚本输出中文乱码**
`open-desktop.ps1` 已内置 `chcp 65001` 切换 UTF-8 代码页；若仍乱码，请确认文件以 **UTF-8（带 BOM）** 保存（仓库内即为该编码），并在运行前执行 `chcp 65001`。

**Q8：MSI 构建报 WiX 相关错误**
MSI 依赖 WiX v3 工具集，`tauri build` 会自动下载；若因代理/网络导致下载不完整，删除 `%LOCALAPPDATA%\tauri\WixTools*` 后重跑构建。

## 7. 验收清单

- [ ] `npm run tauri build -- --bundles msi,nsis` 在 Windows 上构建成功
- [ ] `bundle\nsis\DataSail_0.1.0_x64-setup.exe` 与 `bundle\msi\DataSail_0.1.0_x64.msi` 均存在
- [ ] 双击安装器完成安装，开始菜单出现 DataSail
- [ ] `powershell -ExecutionPolicy Bypass -File scripts\open-desktop.ps1` 一键启动：后端自动拉起（健康检查通过）→ 桌面端打开
- [ ] 登录 admin/admin123，页面正常加载
