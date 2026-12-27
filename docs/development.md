# 接手 DataSail

先在本地跑一遍 [四行订单示例](../README.md#跑通示例)。这条路径覆盖建流程、运行、发布和查结果。动手改之前，先找出用户卡在哪一步。选题见 [翻新计划](renewal-plan.txt)，提交前看 [贡献指南和 PR 示例](../CONTRIBUTING.md)。

## 当前能直接验证的场景

| 想确认什么 | 在界面上怎么做 | 应该看到什么 |
| --- | --- | --- |
| 新用户能开始吗 | 首登改密，点「创建 CSV 示例」 | 进入个人草稿，四个节点从左到右排列 |
| 能改自己的数据吗 | 试运行后把首笔苹果销量从 120 改成 100，再试运行 | 苹果从 630 变成 560，香蕉仍为 460 |
| 能交付给另一个程序吗 | 发布，创建只绑定该流程的 Key，分别请求 JSON 和 CSV | 两种输出与发布时的结果一致 |
| 怎么查一次调用 | 监控 → 最近运行 → 点一条「开放端口」记录 | 有响应预览、耗时和各节点输出 |
| 老账号能找到示例吗 | 流程 → 从模板新建 → 搜索 CSV | 可以命名、创建和试运行第二条流程 |
| 回复会重复吗 | 在另一个窗口提交一张表单，刷新回复页 | 列表只多一条，统计图与回复数一致 |

## 代码从哪里读

| 用户动作 | Web 入口 | 后端入口 |
| --- | --- | --- |
| 登录和切换页面 | [导航与路由](../frontend/src/App.tsx)、[设置](../frontend/src/pages/SettingsPage.tsx) | [登录](../backend/app/routers/auth.py) |
| 创建示例或模板 | [空工作台](../frontend/src/components/FirstFlow.tsx)、[模板数据](../frontend/src/lib/templates.ts)、[模板选择](../frontend/src/components/TemplatePickerModal.tsx) | [流程接口](../backend/app/routers/flows.py) |
| 拖节点、试运行 | [流程编辑器](../frontend/src/pages/flow/FlowEditorPage.tsx)、[画布](../frontend/src/components/FlowCanvas.tsx)、[属性](../frontend/src/components/PropertyPanel.tsx) | [流程结构](../backend/app/engine/dsl.py)、[执行引擎](../backend/app/engine/engine.py) |
| 发布、调用、排查 | [API Key](../frontend/src/pages/ApiKeysPage.tsx)、[监控](../frontend/src/pages/MonitorPage.tsx) | [开放接口](../backend/app/routers/open.py)、[运行器](../backend/app/runner.py) |
| 收集和统计 | [回复页](../frontend/src/pages/FormResponsesPage.tsx) | [公开填写](../backend/app/routers/form_public.py)、[管理接口](../backend/app/routers/forms.py) |

Web 和桌面端共用 [请求客户端](../frontend/src/api/client.ts)。[桌面端](../desktop/src-tauri/src/lib.rs) 负责加载构建后的 Web 界面和连接后端。[移动端](../mobile/src) 是独立的 React Native 项目。

## 改代码时怎么运行

以下命令都从仓库根目录执行。快速体验用 [单端口预览](../README.md#在本机启动)。需要热更新时，关掉占用 8000 的预览，在两个终端分别启动开发服务。

```sh
uv run --directory backend --python 3.12 --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

```sh
npm ci --prefix frontend
npm run dev --prefix frontend
```

打开 [本地开发页](http://localhost:5173/)。Vite 把 `/api`、`/form`、`/share` 代理到后端。前端使用哈希路由，例如 `/#/flows`。后端接口可以在 [接口文档](http://127.0.0.1:8000/docs) 查找。

- **存储**　默认数据目录是 `backend/`。需要独立的本地实例时，在启动进程前将 `DATASAIL_DATA_DIR` 设为新的绝对路径。显式配置的 `DATASAIL_DATABASE_URL` 优先。数据库、密钥和上传文件要一起备份。
- **调度**　`app.preview` 默认使用进程内限流。开发服务如无需 Redis，可在 `backend/.env` 写一行 `DATASAIL_REDIS_URL=`。需要定时调度或多进程协作时看 [Compose 部署](build-docker.md)。
- **依赖**　Python 依赖写在 [pyproject.toml](../backend/pyproject.toml)，修改后执行 `uv lock --directory backend` 并核对锁文件。前端、桌面和移动端各有自己的 `package-lock.json`。从空目录构建用 `npm ci`。

## 只维护一条可重复的上手检查

```sh
npm run build --prefix frontend
uv run --directory backend --locked --group screenshots python -m playwright install chromium --only-shell
uv run --directory backend --locked --group screenshots python ../scripts/screenshot_readme.py --check
```

[检查脚本](../scripts/screenshot_readme.py) 会在随机本机端口启动临时服务，使用全新 SQLite 和演示账户。无需启动常用工作区。脚本在浏览器里创建草稿、发布和创建 Key，核对实际 HTTP 响应，再检查监控、组织和表单。首次运行需要安装 Chromium，截图机器需要能显示中文的字体。

去掉最后一行的 `--check` 可重新生成 [五张 README 截图](assets/)。脚本在整条路径通过后才写图。提交前打开图片，确认没有遮挡、口令、密钥或真实业务数据。

### 按改动选择补充验证

| 改动 | 可以运行的检查 |
| --- | --- |
| 画布或 Web 交互 | `npm run test:layout --prefix frontend`、`npm run lint --prefix frontend`，再走上面的浏览器检查 |
| 后端 | `uv run --directory backend --locked python -m pytest -q -ra`。真实 SQL Server 集成测试需要独立的 `MSSQL_TEST_DSN` |
| Windows | [构建并验收便携包及 Tauri 安装包](build-windows.md) |
| 移动端 | `npm ci --prefix mobile` 后运行 `npm run gate --prefix mobile`。ARM64 试用包在 `mobile/android` 执行 `.\gradlew.bat assembleRelease -PreactNativeArchitectures=arm64-v8a`，使用项目的调试签名 |

旧的 `scripts/e2e_run*`、[路线图](roadmap.md) 和 [设计文档](design.md) 保留历史上下文。旧脚本可能依赖固定端口、账号或已有数据。定位某项历史行为时再读相应脚本。

## 提交前复查

1. 从 [翻新计划](renewal-plan.txt) 或问题报告中选取一个可独立验收的场景。记录原始操作，改完用相同输入对照检查。涉及可视化流程时，把输出值和行数一起核对。
2. 确认 `git diff --cached --stat` 只包含这次需要的文件。排除数据库、运行日志、密钥、本地配置和构建产物。
3. 用 [PR 模板](../.github/pull_request_template.md) 记录操作步骤、预期值、实测值和没有试过的情况。可参考 [表单计数的完整例子](../CONTRIBUTING.md#一份-pr-描述示例)。
