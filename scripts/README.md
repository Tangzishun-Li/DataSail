# 脚本导航

开发入口见 [开发指南](../docs/development.md)。先按目标选脚本，命令从仓库根目录运行。

| 目标 | 入口 | 注意事项 |
| --- | --- | --- |
| 制作 Windows 本机体验包 | [build_portable.py](build_portable.py) · [启动文件](portable/) | 见 [Windows 构建指南](../docs/build-windows.md)。打包前端、后端、运行时和虚构订单。使用独立输出目录可以保留上一版 |
| 构建桌面客户端 | [Windows](build-desktop.ps1) · [Shell](build-desktop.sh) | 客户端需要独立的后端，详见 [桌面构建](../docs/build-desktop.md) |
| 使用容器 | [build-docker.sh](build-docker.sh) | 先看 [部署和迁移](../docs/build-docker.md) |
| 录制产品界面 | [capture_showcase.py](capture_showcase.py) · [演示环境](demo_workspace.py) | 在临时工作区中录制，操作见 [产品图册](../docs/showcase.md) |
| 录制次日换表 | [capture_reuse.py](capture_reuse.py) | 用两天的虚构订单取景。加 `--with-import-clip` 连续录制两天，或加 `--gallery-only` 只补拍工作台、监控和文件页面 |
| 录制定位错误与批量修正 | [capture_guide.py](capture_guide.py) · [准备指南图片](prepare_guide.py) | 选择场景，用公开样表取景。指南的压缩图、四份订单与录制命令见[图册](../docs/showcase.md#重新取景) |
| 打包介绍页、离线指南和图册 | [build_showcase.py](build_showcase.py) | 独立打包三份公开资料，见 [介绍页说明](../website/README.md) |

## 旧脚本为什么还在

旧版 `e2e_run*`、`run*_smoke.sh` 和 `screenshot_readme.py` 包含历史验证步骤，部分脚本依赖相对路径或相互调用。保留这些入口可供维护旧版时查阅。日常翻新按 [开发约定](../AGENTS.md) 工作，实际报错时仅处理报错和直接相关的路径。录制产品素材用上表的取景脚本。

早期移动端调研脚本在 [docs/archive/mobile](../docs/archive/mobile/)。临时数据库、上传文件、日志、录制用账号和令牌请留在本机。
