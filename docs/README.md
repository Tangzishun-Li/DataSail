# DataSail 文档导航

| 想做的事 | 从这里开始 |
| --- | --- |
| 第一次处理自己的 Excel 或 CSV | [启动与示例](../README.md#跑通示例) · [示例订单](../examples/quickstart/store-orders.csv) |
| 边看边操作 | [打开本机图文指南](http://127.0.0.1:8000/guide/index.html) · [离线使用和打包](../website/README.md) · [查错与批量修正](../README.md#查错与批量修正) |
| 查找页面、查看实录 | [功能入口](feature-map.md) · [界面图册](showcase.md) · [静态介绍页](../website/README.md) |
| 本机使用或给团队部署 | [Windows 便携包](build-windows.md) · [桌面客户端](build-desktop.md) · [Linux](build-linux.md) · [Docker](build-docker.md) |
| 看最近在做什么 | [翻新计划](renewal-plan.txt) · [编辑器方案](editor-plan.md) · [调研资料](research/) · [变更记录](../CHANGELOG.md) |
| 接手开发 | [贡献指南](../CONTRIBUTING.md) · [开发约定](../AGENTS.md) · [页面与源码](development.md) · [脚本导航](../scripts/README.md) |
| 回顾旧设计或恢复分支 | [仓库指南](repository-guide.md) · [资料归档](archive/) · [早期路线图](roadmap.md) · [版本约定](versioning.md) |

## 根目录结构

- `frontend/` 和 `backend/` 分别放 Web 界面、接口和执行引擎。`desktop/` 和 `mobile/` 保留桌面客户端与原生移动端。
- `examples/` 放示例输入，`scripts/` 放构建、录制及历史维护工具。`website/` 放静态产品介绍。
- `docs/assets/` 收录当前产品截图和录屏。早期取景和迭代记录有独立的[归档索引](archive/README.md)。
- `dist/release/` 可能含早期构建。确定版本时请查看对应来源和校验文件。不要把已经启动过的本地数据目录加入提交。
