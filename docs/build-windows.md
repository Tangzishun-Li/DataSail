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
- 服务只绑定本机地址。数据库、密钥、附件和日志默认保存在解压目录下的 `data` 中。

便携包里有四份示例订单。在工作台导入 `store-orders.csv`，按 [示例步骤](../README.md#跑通示例) 修正 C4 并查看销售汇总。再用 [换表复用](../README.md#第二天换一张表) 处理 `store-orders-next.csv`。练习批量修正用 `store-orders-issues.csv`，练习从计算节点定位原表用 `store-orders-zero.csv`。点顶栏书本图标打开本机指南。

### 从源码生成

准备 Windows x64、Node.js 22.18 或更新版本、npm 和 uv。首次构建会下载运行时和依赖。

```powershell
uv run --no-project --python 3.12 python scripts/build_portable.py
```

[打包脚本](../scripts/build_portable.py) 默认执行 `npm ci`、前端生产构建和后端锁文件导出。它从 uv 安装独立 Python 3.12 到项目构建缓存，按哈希安装运行时依赖。后端只复制 `app` 下的 Python 源码。若已为当前代码构建好 `frontend/dist`，可在命令末尾加 `--use-built-web`，省去重复构建。

需要保留上一份压缩包时，可加 `--output-dir dist/release/p1`。脚本会检查启动器参数和 ZIP 完整性。通过这两项只说明启动器可以读取参数、文件能正常解压，实际体验和未覆盖范围请另行说明。

## Tauri 桌面客户端

还需 Rust、Windows C++ 构建工具及 WebView2 运行时。通常选择 Rust MSVC 工具链和 Visual Studio 的「使用 C++ 的桌面开发」工作负载。也可以用安装了 GCC 和 windres 的 MinGW 环境。首次打包还要下载 WiX 和 NSIS。

```powershell
.\scripts\build-desktop.ps1
```

[构建脚本](../scripts/build-desktop.ps1) 使用锁文件安装前端与桌面依赖，让 Tauri 编译一次前端，生成两种安装包。MinGW 构建会同时打包 `WebView2Loader.dll`。当前 NSIS 配置为整机安装，可能请求管理员权限。

Windows 客户端需要能访问已启动的后端。可以按上面的方法启动体验包，也可以在仓库内运行 [README 的预览命令](../README.md#在本机启动)。如果使用已有服务，请填入对应的服务地址，使用原账号登录。

## 分发与升级

- **对外分发**　使用打包脚本生成的原始 ZIP 或安装器。不要分享已运行过的便携版目录，其中包含本机数据和密钥。分发桌面客户端时，注明需要单独的后端。
- **升级便携版**　先停止服务，备份整个 `data` 文件夹，包括隐藏文件。保留旧目录，把新版解压到新目录，再复制一份 `data` 过去。
- **切回旧版**　停止新版服务，保留新版数据，回到旧目录使用升级前的数据启动。升级后新增的数据不会自动同步回旧版。
