# 接手 DataSail

先选一个用户要完成的动作，再从下表找代码。当前方向见 [翻新计划](renewal-plan.txt)、[编辑器方案](editor-plan.md) 和 [功能分区](feature-map.md)。协作与交付按 [开发约定](../AGENTS.md) 执行。

## 代码从哪里读

| 用户动作 | Web 入口 | 后端入口 |
| --- | --- | --- |
| 登录和切换页面 | [导航与路由](../frontend/src/App.tsx)、[设置](../frontend/src/pages/SettingsPage.tsx) | [登录](../backend/app/routers/auth.py) |
| 从工作台继续处理 | [工作台](../frontend/src/pages/DashboardPage.tsx)、[流程快捷操作](../frontend/src/pages/flow/FlowShortcuts.tsx)、[搜索](../frontend/src/components/CommandPalette.tsx) | [流程和编辑器数据](../backend/app/routers/flows.py)、[调度摘要](../backend/app/routers/schedules.py) |
| 管理文件和数据源 | [文件](../frontend/src/pages/FilesPage.tsx)、[数据源](../frontend/src/pages/DataSourcesPage.tsx) | [文件接口](../backend/app/routers/files.py)、[数据源接口](../backend/app/routers/datasources.py) |
| 换表与核对引用 | [表格预览](../frontend/src/components/FileInfoDialog.tsx)、[换一个节点](../frontend/src/components/ReuseFileDialog.tsx)、[替换文件](../frontend/src/components/FileReplacementDialog.tsx) | [工作表与表头差异](../backend/app/services/file_replacement.py)、[直接引用和条件更新](../backend/app/routers/files.py) |
| 导入表格、映射字段、修改错误值 | [导入窗口](../frontend/src/components/ImportFlowDialog.tsx)、[映射规则](../frontend/src/lib/fileImport.ts)、[预览与修正](../frontend/src/components/import/Preview.tsx) | [文件预览接口](../backend/app/routers/files.py)、[导入与转换](../backend/app/engine/nodes/file_import.py) |
| 库存表生成补货清单 | [导入模式和五个节点](../frontend/src/lib/fileImport.ts)、[样表演示](../frontend/public/guide/stock.js) | [校验和统计](../backend/app/engine/nodes/file_import.py)、[导入约定](../backend/app/engine/dsl.py) |
| 文件影响和覆盖 | [引用清单](../frontend/src/components/FileUsageImpact.tsx) | [可见调用路径](../backend/app/services/flow_links.py)、[替换核对](../backend/app/services/file_replacement.py) |
| 批量修正与下载问题 | [批量编辑](../frontend/src/components/import/BatchEditor.tsx)、[筛选和撤销](../frontend/src/components/import/review.ts) | [校验和预览](../backend/app/engine/nodes/file_import.py)、[CSV 问题清单](../backend/app/services/import_issues.py) |
| 从报错回到单元格 | [相关单元格](../frontend/src/components/NodeIssueDetails.tsx)、[原表窗口](../frontend/src/components/ReuseFileDialog.tsx) | [反查文件行列](../backend/app/engine/lineage.py)、[试运行](../backend/app/routers/flows.py) |
| 创建示例或模板 | [空工作台](../frontend/src/components/FirstFlow.tsx)、[模板数据](../frontend/src/lib/templates.ts)、[模板选择](../frontend/src/components/TemplatePickerModal.tsx) | [流程接口](../backend/app/routers/flows.py) |
| 拖节点、试运行 | [流程编辑器](../frontend/src/pages/flow/FlowEditorPage.tsx)、[画布](../frontend/src/components/FlowCanvas.tsx)、[属性](../frontend/src/components/PropertyPanel.tsx) | [流程结构](../backend/app/engine/dsl.py)、[执行引擎](../backend/app/engine/engine.py) |
| 看输入、调参数、看输出 | [节点面板](../frontend/src/components/NodeDataPanel.tsx)、[规则表单](../frontend/src/components/TransformRules.tsx) | [转换](../backend/app/engine/nodes/transforms.py)、[合并](../backend/app/engine/nodes/joins.py) |
| 找步骤、看汇总明细 | [节点库](../frontend/src/components/NodePalette.tsx)、[快捷步骤](../frontend/src/lib/paletteSteps.ts)、[节点对照](../frontend/src/components/NodeInspector.tsx) | [计算规则](../backend/app/engine/nodes/transforms.py)、[运行快照](../backend/app/run_snapshot.py) |
| 比较版本、恢复草稿 | [版本历史](../frontend/src/components/VersionHistoryModal.tsx)、[流程列表](../frontend/src/pages/FlowsPage.tsx) | [保存与发布](../backend/app/routers/flows.py)、[版本差异](../backend/app/engine/diff.py) |
| 查旧接口是否还在用 | [各版调用](../frontend/src/components/VersionActivity.tsx) | [按版本聚合](../backend/app/services/publication.py)、[可见范围与时间窗口](../backend/app/services/run_queries.py) |
| 发布预览与清理 | [影响预览](../frontend/src/components/PublishReviewDialog.tsx) | [发布计划](../backend/app/services/publication.py)、[发布事务](../backend/app/routers/flows.py) |
| 固定子流程版本 | [子流程配置](../frontend/src/components/PropertyPanel.tsx) | [运行时解析](../backend/app/runner.py)、[引用校验](../backend/app/engine/validator.py)、[备份恢复](../backend/app/routers/backup.py) |
| 发布、调用、排查 | [API Key](../frontend/src/pages/ApiKeysPage.tsx)、[监控](../frontend/src/pages/MonitorPage.tsx) | [开放接口](../backend/app/routers/open.py)、[运行器](../backend/app/runner.py) |
| 查运行历史和耗时 | [运行详情](../frontend/src/components/RunDetailDrawer.tsx)、[状态和来源](../frontend/src/lib/runLabels.ts) | [日期与访问范围](../backend/app/services/run_queries.py)、[历史](../backend/app/routers/runs.py)、[统计](../backend/app/routers/stats.py) |
| 预约和取消任务 | [任务](../frontend/src/pages/SchedulesPage.tsx)、[运行详情](../frontend/src/components/RunDetailDrawer.tsx) | [任务接口](../backend/app/routers/schedules.py)、[到期认领](../backend/app/scheduler.py)、[执行与取消](../backend/app/runner.py) |
| 收集和统计 | [回复页](../frontend/src/pages/FormResponsesPage.tsx) | [公开填写](../backend/app/routers/form_public.py)、[管理接口](../backend/app/routers/forms.py) |

Web 和桌面端共用 [请求客户端](../frontend/src/api/client.ts)。[桌面端](../desktop/src-tauri/src/lib.rs) 负责加载构建后的 Web 界面和连接后端。[移动端](../mobile/src) 是独立的 React Native 项目。

## 改代码时怎么运行

只想用一下 DataSail，可以按 [单端口预览](../README.md#在本机启动) 启动。改代码需要热更新时，先关掉占用 8000 端口的预览，再从仓库根目录打开两个终端。

第一个终端启动后端，uv 会准备 Python 3.12 和所需依赖。

```sh
uv run --directory backend --python 3.12 --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

第二个终端启动前端。使用 Node.js 22.18 或更新版本，仅首次安装或锁文件变动后需要执行第一行。

```sh
npm ci --prefix frontend
npm run dev --prefix frontend
```

打开 [本地开发页](http://localhost:5173/)。Vite 把 `/api`、`/form`、`/share` 代理到后端。前端使用哈希路由，例如 `/#/flows`。后端接口可以在 [接口文档](http://127.0.0.1:8000/docs) 查找。

- **存储**　默认数据目录是 `backend/`。需要独立的本地实例时，在启动进程前将 `DATASAIL_DATA_DIR` 设为新的绝对路径。显式配置的 `DATASAIL_DATABASE_URL` 优先。数据库、密钥和上传文件要一起备份。
- **数据库升级**　先读 [运行索引、预留空间和回退](database-indexes.md)。SQLite 老库首次启动会补索引，已有 PostgreSQL 库按需单独维护。连接和文件的复用范围见 [单次运行资源](../backend/app/run_sources.py)。
- **调度**　`app.preview` 默认使用进程内限流。开发服务如无需 Redis，可在 `backend/.env` 写一行 `DATASAIL_REDIS_URL=`。需要定时调度或多进程协作时看 [Compose 部署](build-docker.md)。
- **依赖**　Python 依赖写在 [pyproject.toml](../backend/pyproject.toml)，修改后执行 `uv lock --directory backend`。前端、桌面和移动端各有自己的 `package-lock.json`。

## 改动涉及多个页面时

- **草稿与运行**　读取编辑器数据时保存 `draft_revision`，修改、发布、回滚或试运行时带上 `expected_revision`。写入的 `409` 表示需先核对草稿。试运行用 `412` 表示版本变化，`409` 仍表示流程正忙。旧客户端省略该字段时保留原行为。文件版本单独核对。
- **表格定位**　只对可确认的文件路径传递行列关系。索引和映射放在数据帧的私有属性，公开结果只包含业务字段。重放历史只传运行、流程和节点编号，再按当前权限取运行记录与原表。详见[来源追溯](research/p1-errors.md)。
- **操作指引**　按钮旁保留数据状态、必要风险提示和操作本身。把教学步骤放到[产品指南](../frontend/public/guide/index.html)的相应章节。新章节保持左侧目录和正文顺序一致，页面通过 [GuideLink](../frontend/src/components/GuideLink.tsx) 直接指向章节或小节。图片、样表和离线包的更新方法见[取景说明](showcase.md#重新取景)。

## 遇到报错时

本轮翻新默认不写、不跑测试。旧的 `scripts/e2e_run*` 等脚本保留在仓库里，日常开发不运行。构建、部署或使用时实际遇到错误，再从报错位置处理。

- **启动或构建失败**　找到出错终端里的第一条具体错误，修正后只重跑失败的命令。
- **页面或接口报错**　从页面提示和对应的后端日志定位请求。流程运行失败时，可在「监控 → 最近运行」打开那次记录，查看节点输出。

## 提交与恢复

按 [脚本导航](../scripts/README.md) 找构建和取景工具。重拍示例请用 [产品图册中的命令](showcase.md#重新取景)。旧版方案和报告有 [归档索引](archive/README.md)。只看主线、找回历史分支或了解合并策略，请读 [仓库指南](repository-guide.md)。

一个改动围绕一个用户问题，方便独立撤销。按 [PR 模板](../.github/pull_request_template.md) 简述问题和变化，[表单计数的例子](../CONTRIBUTING.md#一份-pr-描述示例) 可供参考。数据库、运行日志、密钥、本机配置和构建产物留在本地。

改动涉及数据位置或部署配置时，先备份原数据和配置，写明如何切回旧版。撤销代码不会自动恢复数据。具体操作见 [Windows 构建指南](build-windows.md) 和 [Docker 部署说明](build-docker.md)。
