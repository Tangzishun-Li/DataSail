# 在 Windows 上运行和构建 DataSail

| 想做什么 | 选择哪个文件 | 需要另开后端吗 |
| --- | --- | --- |
| 解压后在浏览器里试用 | `DataSail-…-windows-x64-portable.zip` | 不需要，包含 Python、后端和 Web 页面 |
| 用原生窗口连接服务 | `DataSail_…_x64-setup.exe` 或 `DataSail_…_x64_en-US.msi` | 需要。默认地址为 `http://127.0.0.1:8000` |

两个安装器提供同一个桌面客户端，任选一个即可。本地构建没有代码签名，也没有开启签名自动更新。版本沿用仓库配置。以下命令在仓库根目录用 PowerShell 执行，产物在 `dist\release`。

## 本机体验包

解压整个 ZIP 到可写目录，双击 `Run-DataSail.cmd`。首次启动打开 [本机页面](http://127.0.0.1:8000/)。用 `admin` 和初始密码 `admin123` 登录，设置新密码。停止时回到启动窗口按 `Ctrl+C`。重启服务后需要再次登录。

- 端口已被占用时，在解压后的 `DataSail` 目录运行 `.\Run-DataSail.cmd --port 8001`。同一份数据只开一个实例。
- 想配合桌面端使用，先在解压目录运行 `.\Run-DataSail.cmd --no-browser`，再启动桌面端。
- 服务只绑定本机地址。默认在解压目录下的 `data` 保存数据库、密钥、附件和日志。升级前先停服，备份整个 `data` 文件夹，包括隐藏文件。解压新版到新目录，再复制 `data` 过去。分发时只使用未运行过的原始压缩包。

### 从源码生成

准备 Windows x64、Node.js 22.18 或更新版本、npm 和 uv。首次构建会下载运行时和依赖。

```powershell
uv run --no-project --python 3.12 python scripts/build_portable.py
```

[打包脚本](../scripts/build_portable.py) 默认执行 `npm ci`、前端生产构建和后端锁文件导出。它从 uv 安装独立 Python 3.12 到项目构建缓存，按哈希安装运行时依赖。后端只复制 `app` 下的 Python 源码。若刚按 [开发指南](development.md) 验证过 `frontend/dist`，可以加 `--use-built-web` 复用同一份前端。

## Tauri 桌面客户端

还需 Rust、Windows C++ 构建工具及 WebView2 运行时。通常选择 Rust MSVC 工具链和 Visual Studio 的「使用 C++ 的桌面开发」工作负载。也可以用安装了 GCC 和 windres 的 MinGW 环境。首次打包还要下载 WiX 和 NSIS。

```powershell
.\scripts\build-desktop.ps1
```

[构建脚本](../scripts/build-desktop.ps1) 使用锁文件安装前端与桌面依赖，让 Tauri 编译一次前端，生成两种安装包。MinGW 构建会同时打包 `WebView2Loader.dll`。当前 NSIS 配置为整机安装，可能请求管理员权限。

Windows 客户端需要能访问已启动的后端。可以按上面的方法启动体验包，也可以在仓库内运行 [README 的预览命令](../README.md#在本机启动)。如果使用已有服务，先确认服务地址和账号。`GET /api/health` 应返回 `status` 为 `ok`、`app` 为 `DataSail`。

## 怎么验收

1. 把 ZIP 解压到全新目录。确认第一次启动才出现 `data`，且浏览器可以打开。
2. 跑 [订单示例](../README.md#跑通示例)，发布后核对 JSON 和 CSV，再关闭并重启服务。确认已保存的流程仍在。
3. 在已经启动本机后端的环境中，可以从 `desktop\src-tauri` 执行 `cargo test --locked --release` 复查客户端请求通道。正式交付安装包前，还应在目标机器上分别验证安装、登录、调用和卸载。
