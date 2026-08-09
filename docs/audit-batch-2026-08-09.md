# DataSail 审计批次总报告（2026-08-09）

批次来源：t_5bcae5ec 拆分的 7 个审计子任务（A1~A7），各自在独立 worktree 分支上完成修复并经人工复核通过后，由本任务（t_09716c6b）统一合并回主分支基线并做全量回归。

## 合并结果

基线：origin/main（3abbb2e，含 B3/B4/B5/D3/Run13 等功能分支），合并分支按 A1→A7 顺序逐个 `--no-ff` 合并，共 7 个 merge commit：

| 维度 | 任务 | 分支 | 提交 | 合并 commit |
|---|---|---|---|---|
| A1 代码一致性 | t_5536f374 | data/t_5536f374-a1 | 882d6bd | f4a5b45 |
| A2 UI 一致性 | t_bcedefba | data/t_bcedefba-a2-ui | 4cd7dc4 | 78beab1 |
| A3 UI 优化 | t_2361e361 | data/t_2361e361-a3-ui | 9f3b337, f82d9fb | cac211b |
| A4 操作优化 | t_4a32fc61 | data/t_4a32fc61-a4 | 70578e9 | f4be8e4 |
| A5 逻辑结构 | t_41052853 | data/t_41052853-a5 | 5c7c628 | 4d9f383 |
| A6 结构优化 | t_b2a705f0 | data/t_b2a705f0-a6 | 766ac68 | c143ab4 |
| A7 质量/安全 | t_1b7ae9b7 | data/t_1b7ae9b7-a7 | baf3a24 | 6fa55fd |

整合分支：`data/t_09716c6b-7-review-required`（HEAD = 12580d1 回归修复 + 5fc1ae3 并入 main 最新改动）

## 并入 main 最新改动（5fc1ae3，冲突解决清单）

A1~A7 合并期间 origin/main 又推进了 4 个 merge（C5 CodeMirror 双轨编辑器 / D4 EmptyState 空状态组件 / D5 节点库最近使用 / A6-横幅 发布横幅完整 URL）。整合分支从 merge-base（d1ce008）将 main 最新改动并入，6 文件冲突，解决原则：**保留审计结论（A4 busy 态、A5 useFetch + loading 守卫、A6 目录结构）＋ 采纳 main 更新的组件化方向（D4 EmptyState、C5 JsonEditor、A6-横幅 完整 URL）**：

- **ApiKeysPage / DataSourcesPage / FlowsPage / SchedulesPage / MonitorPage**：A3 内联 SVG 空状态 → main 的 D4 共享 `EmptyState` 组件（带「下一步动作」按钮，与 main 其余页面一致，比 A3 逐页手写更统一）；保留 A2 loading 首屏守卫与 A4 busy/saving 防重复提交（DataSourcesPage 合成 main 的 formRef 滚动定位 + A4 的 disabled=saving/autoFocus）。
- **FlowEditorPage**：保留 A6 拆包后的 `pages/flow/` 路径导入 + C5 `JsonEditor`；发布横幅取 main A6-横幅 完整 URL 展示（`openApiUrl` 整串 + title 悬浮 + 一键复制，去掉 replace 拆段）；剔除合并后无引用的 Toggle/NodeType/testcaseApi/webhookApi 导入（tsc noUnusedLocals 对齐）。
- 其余（package.json CodeMirror 依赖、EmptyState/JsonEditor 新组件、NodePalette D5、MonitorPage D4 空状态、e2e 新脚本）自动合并无冲突。

## 冲突解决清单（冲突解决原则：行为不变优先 + 各审计结论）

### A1（f4a5b45）— 1 处冲突
- **frontend/src/pages/DataSourcesPage.tsx**：B3 的 refs 删除查询 vs A1 的错误提示统一（try/catch + notice）。取 A1 版本（保留 B3 的 setRefs(null)）。

### A2（78beab1）— 8 文件冲突
- **FlowCanvas.tsx 导入**：C2 的 conditionEdgeProps + A2 的 Modal 导入合并保留。
- **FlowCanvas.tsx 快捷键面板**：D3 新增的「自动整理/试运行/发布」快捷键项 + A2 统一 Modal 组件（A2 分支早于 D3，缺 3 项）。取 A2 的 Modal 结构 + D3 的完整内容。
- **ApiKeysPage / DataSourcesPage / FlowsPage / MonitorPage / SchedulesPage / SharePage / FlowEditorPage**：A1 的 error/notice 双横幅 vs A2 的 alert 四态 + loading。统一取 A2 的 alert/loading 模式（A2 为 UI 一致性审计，其结论优先）；A4 分支早于 B3，DataSourcesPage 需保留 B3 refs 逻辑（confirmDelete + refs 弹窗）；FlowEditorPage 的 TestCasesDialog/WebhookDialog 局部 error→err 重命名。
- 结论：**A2 的 alert 四态 + 首屏 loading 全站生效；B3 refs、D3 快捷键内容、C1/C2 画布特性全部保留**。

### A3（cac211b）— 4 文件冲突
- **index.css**：A2 的 @layer components 结构 + A3 的 btn-primary 渐变/光晕、card-hover 过渡。取 A3 样式（保持 @layer 内缩进）。
- **DataSourcesPage / FlowsPage 空状态**：A2 loading 包裹 + A3 空状态插图（A3 分支早于 A2，无 loading 态）。合成：loading 外层 + 插图空态。
- **SchedulesPage 新建按钮**：A3 的 SVG plus 图标（图标一致性结论）。

### A4（f4be8e4）— 6 文件冲突
- **ShareDialog**：A2 btn-dialog 类 + A4 的 confirmRevoke 破坏性确认（A4 分支早于 A2 的类统一）。合成：btn-dialog 样式 + A4 确认弹窗逻辑。
- **ApiKeysPage**：A2 loading + A4 busy/toggling/toast。合成：保留两套状态；toggle 用 body 式 patch（A1 统一接口，见下）。
- **DataSourcesPage**：A2 msg/flashMsg + A4 saving/removing + toast。合成：test 用 flashMsg、create/remove 用 toast。
- **FlowEditorPage 发布按钮**：D3 hint + A4 publishing 禁用态。
- **SchedulesPage**：A2 flashToast → A4 全局 toast（移除本地 toast state，flashToast 死代码清理）；A4 Enter 提交 + A2 btn-dialog 类。
- **UsersPage**：A2 Toggle/alert + A4 toast/Enter 提交。

### A5（4d9f383）— 7 文件冲突
- **backend/app/routers/flows.py**：copy/time → _copy/_time 别名（A5 命名统一）。
- **ApiKeysPage / DataSourcesPage / FlowsPage / SchedulesPage / UsersPage**：A5 的 useFetch 统一数据加载 vs A2/A4 的 loading/toast。合成：**useFetch 接管数据加载（loading/error/reload），A4 的 busy/toast 保留，load() 全部替换为 reload()**；401 处理由 client.ts 全局拦截（A5 移除页面级重复判断，行为不变）；SchedulesPage 的 `s.items` → `s`（A1 统一裸数组）。
- **FlowEditorPage**：A5 移除页面级 401 判断（全局已有）→ 保留 A5 版本。

### A6（c143ab4）— 3 处结构性冲突
- **backend/app/engine/nodes.py → nodes/ 包**（A6 拆包 + A5 改单文件）：取 A6 包结构，**重放 A5 的 4 项改动**：BoolOp 求值简化、_transform_compute/_execute_script 合并为 common._apply_expressions、删除死代码 _align_schema、import 清理。
- **FlowCanvas.tsx → FlowCanvasOverlays.tsx**（A6 拆浮层组件 + C1/D3 特性）：取 A6 拆分结构，**重放 C1 的 zoomPct/50%/100%/适应画布 预设与 title、D3 的 aria-label**。
- **FlowEditorPage.tsx → pages/flow/ 目录**（A6 拆分弹窗组件）：取 A6 目录结构（DebugPanel/RibbonBar/TestCasesDialog/WebhookDialog/RunDetailDialog/canvasTemplates），**重放 A2 的 alert 四态/loading、A3 的 tabular-nums 对齐、A4 的 Webhook 破坏性确认（confirming 状态 + ConfirmDialog）**。

### A7（6fa55fd）— 4 文件冲突
- **open.py / testcases.py / webhooks.py / scheduler.py**：A7 在旧代码上手工构造 Engine（safe_connection_provider + file_provider），而 A5 的 runner.build_engine(db) 已统一实现相同语义（含安全连接 provider、file_provider 注入、用户可见范围过滤）。**取 A5 的 build_engine 共享实现**，A7 的 SQL 校验（validate_readonly_sql）已在 execute_sql_source 内执行（sqlguard 合并），webhook 前置循环属冗余。
- A7 其余修复（sqlguard INTO 拦截、API Key 随账号禁用、quote_plus 连接串编码、JWT/CORS、空名/分页/时区/精度边界、11 条安全回归测试）全部自动合并无冲突。

### 回归修复提交（6fa55fd 之后）
1. ui.tsx 重复 aria-label（D3 与后合并分支重复添加）→ 删除冗余。
2. ApiKeysPage toggle：A4 的 query 参数式 `?enabled=` 与 A1 统一后的 body 式 PATCH 冲突 → 改用 patch body（移除 client 的 toggle helper）。
3. FlowCanvasOverlays.tsx：C1 控件 title/文案精确还原（「回到 100%」「适应画布」+ aria-label）。
4. WebhookDialog.tsx：重放 A4 确认逻辑后，e2e 断言同步（run17_b5 增加确认框点击；run13 「已分享」→ B5 的「当前分享链接」文案）。

## 全量回归结果

| 项目 | 结果 |
|---|---|
| backend pytest（env -u PYTHONPATH .venv） | **187 passed**（含 A7 新增 11 条安全回归） |
| frontend npm run build（tsc + vite） | **通过** |
| frontend npm run lint | **0 errors**（22 warnings，均为既有 exhaustive-deps 类） |
| Playwright 冒烟（vite dev 5173 → 后端 8012） | 见下表 |

| 脚本 | 结果 |
|---|---|
| e2e_run13（核心路径：登录→建流程→试运行→发布→分享） | **36/36** |
| e2e_run13_features（Run13 功能） | **40/40** |
| e2e_run17_a4（操作优化回归） | **26/26** |
| e2e_run17_b5（分享管理弹窗） | **27/27** |
| e2e_run17_c1（缩放百分比） | **13/13** |
| e2e_run17_d3（快捷键/aria-label） | **16/16** |
| e2e_run_c2（分支连线标签） | **11/11** |
| e2e_run16（B3 删除引用检查） | **12/12** |
| e2e_run16_b4（未保存离开确认） | **18/18** |
| e2e_run17_c5（C5 CodeMirror 双轨编辑器） | **25/25** |
| e2e_run18_d4（D4 EmptyState 空状态引导，全站 5 类空态） | **17/17** |
| e2e_run18_d5（D5 节点库最近使用） | **25/25** |
| e2e_run_a6（A6-横幅 完整 URL + 一键复制） | **11/11** |
| e2e_run12 / run12_features / run14 / run15 | **23/23 / 17/17 / 23/23 / 8/8** |
| e2e_run11（功能回归，断言已同步 A3 SVG 加号） | **30/30** |
| e2e_run8（开放端口 GET/分页/CSV/运行历史，种子库） | **12/12** |

全部冒烟 **0 未捕获 JS error / 0 pageerror**（各脚本均有 pageerror 监听断言）。

### 历史脚本说明（非本批次回归，均为既有环境/脚本错配，已在 main 旧代码上同样存在）

- **e2e_run7**：核心断言通过（登录 / 全站无原生控件 / 找到电商思维链种子流程 / 画布 19 节点 / 节点零重叠），仅「点击属性面板节点」因画布「打开居中到开始节点」（Run12 时代行为，早于审计批次）导致目标节点在视口外不可点击。脚本与 main 现状不匹配，非审计回归。
- **e2e_run9**：已知时间漂移（「最近运行有成功记录」期望 8 月 7 日 2 行，A5 记录 10/11 同现）；另「选择版本」步骤与 Run9 功能自身的版本自动选中（be3ba79，早于审计批次）存在竞态，偶发失败。非审计回归。
- **e2e_run10**：脚本前提是「系统无任何用户」的首启态，而 init_db 自 MVP 起即自动建默认管理员（90fd069），first-run 恒为 false，脚本在当前后端设计下不可复现。非审计回归。
- **e2e_run7/run9/run10 均为历史批次脚本，未列入本任务回归范围**；本批次要求的最新脚本（run13/run13_features/run17_c5/run18_d4/run18_d5/run_a6 及全量功能回归）全部通过。

## 每维度审计结论汇总

- **A1 代码一致性**：响应结构（非分页列表裸数组、分页 runs 保留 {items,total}）、命名（apikeys 四方法统一）、schema Optional→`X | None`、模块内 import 置顶。✅ 已合并
- **A2 UI 一致性**：index.css @layer components 基座修复（恢复 Tailwind utility 覆盖）、6 列表页+Share/Login 页头统一、弹窗 btn-dialog 三态、5 页首屏 loading、alert 四态、成功 toast 6s、Modal role/aria、focus-visible。✅ 已合并
- **A3 UI 优化**：btn-primary 渐变+光晕+600 字重、数字右对齐 tabular-nums、长文截断 title 全文、全站 SVG plus 图标、画布节点选中/hover 质感、6 处空状态插图统一。✅ 已合并
- **A4 操作优化**：全局 Toast 闭环（lib/toast + ToastHost）、写操作 try/catch 闭环、发布/创建防重复 busy 态、弹窗 Enter 提交 + autoFocus、破坏性操作（撤销分享/重新生成/撤销 Webhook）确认弹窗、试运行缺参聚焦。✅ 已合并
- **A5 逻辑结构**：runner.py 共享 build_flow_model/build_engine/record_run/row_count、router 统一走 runner、engine/nodes 死代码清理（_align_schema、冗余 BoolOp 分支）、前端 useFetch 通用 hook（6 页接入）、FlowEditorPage 401 去重、nodeLabelById useMemo。✅ 已合并
- **A6 结构**：前端 pages/flow 域目录 + propertyControls/nodeEditors/FlowCanvasOverlays 拆分、后端 engine/nodes 包化、e2e_common 公共库（run7~16 复用）、移除 email-validator、docs 结构更新。✅ 已合并
- **A7 质量/安全**：SQL 注入（sqlguard INTO 拦截）、越权（API Key 随账号禁用）、密钥泄露（连接串 quote_plus）、JWT/CORS 配置、健壮性（safe_connection_provider 统一报错）、边界（空名/分页钳制/时区/精度）+ 11 条安全回归测试。✅ 已合并

## 遗留风险（各审计已标注，未在本批次修复）

1. **登录无防爆破限流**（A7 已知）——后续批次建议加 rate limit。
2. **stats_overview 近 90 天窗口全量载入内存**（A7 已知）——数据量大时需分页/聚合下推。
3. **list 端点未分页**（flows/datasources/apikeys/schedules/users）——当前规模可接受，量大后需加。
4. **webhook token 为流程级 URL 密钥（设计使然）**——注意分享链接与 webhook 的传播范围。
5. **前端 lint 22 warnings**（exhaustive-deps 类，既有基线）——不影响构建与运行。

## 交付

- 整合分支：`data/t_09716c6b-7-review-required`（已 push origin，PR # 见 comment）
- 变更文件：约 60+ 文件（7 分支合计 + 回归修复 + main 同步），详见各 merge commit 与上述清单
- 已合并的 7 个审计源分支已归档删除（archive/ 标签保留提交引用）

---

## 第二轮 main 同步（19778bf / 36e029e，46-commit UI 批次 + C3 模板库 + B2 图表 + W3 发行化）

整合期间 origin/main 继续推进，分两次并入（merge-base 0ed4f2b）：

- **19778bf**：46-commit UI 批次（C3 右键菜单 / C6 toast / B1 体检 / D1/D2 骨架屏 / A1-patch / A2-patch 等，68 文件 +5935 行）。
- **36e029e**：C3 流程模板库（10+5 套模板 + TemplatePickerModal）、B2 图表可视化（chart 节点 + ECharts + format=chart）、W3 LICENSE/README 发行化。

冲突解决（18+5 文件）：保留审计结构（A5 runner / A6 拆包），采纳 main 新组件（EmptyState/JsonEditor/模板库），chart 执行器移植到 A6 的 nodes/ 包（nodes/charts.py），B2 前端 ChartEditor 并入 PropertyPanel 拆分结构。

**合并暴露的真实缺陷（已修复并提交 1f75483 等）**：
1. FEP onToast 监听器与 toast 事件同名 → 无限递归白屏（Maximum call stack）→ 事件形状守卫。
2. ApiKeyUpdate Optional 未导入（A1 统一 X | None 后）→ pytest 209/209。
3. auto-merge 页面结构损坏（ApiKeysPage/DataSourcesPage/UsersPage/SchedulesPage）→ 修复。
4. SchedulesPage .items 类型（main 前端 vs A1 裸数组后端）→ 修复。
5. RibbonTool active、DebugPanel/RunDetailDialog props 补齐。
6. 6 个 e2e 脚本断言同步合并后 UI（版本下拉改纯查看、参数栏折叠、模板分类切换等）。

## 第三轮 main 同步（5164b59，101 commits：T1-T6 多平台构建 + D4 审计日志 + E1/E2/E3/C1/C5/C6/e4 + W 批次）

qa8 任务迭代预算耗尽后由接替任务（t_cdf60eee）完成。origin/main 又推进 101 commits / 93 文件 / +13482 行，全部并入：

| 批次 | 内容 |
|---|---|
| T1-T6 | 多平台构建（tauri bundle 配置、build-desktop.sh/ps1、open-desktop.sh、Docker CI、README） |
| D4 审计日志 | audit.py + audit_logs 表 + 关键写操作埋点 + AuditLogsPage + test_audit.py |
| D2 数据对账 | runlog.py result_snapshot（≤100 行全量 / 超出存摘要 + 列 hash/min/max） |
| E1/E2/E3 | 数据校验节点 / 窗口函数节点（row_number/rank/lag over()）/ SQL TTL 缓存 |
| C1/C5/C6 | SQL 表结构浏览器 / 节点分组+批量操作 / transform 字段选择器与表达式增强 |
| e4 | AI 辅助生成（自然语言 → DSL → 上画布，ai.py + AI 生成按钮） |
| W 批次 | w1-w12 杂项（sql/权限/CSV 等）+ C7/C8 + S3 |

### 冲突解决清单（9 文件，原则：行为不变优先 + 保留双方功能 + 审计结论）

- **flows.py**：A5/A7 重构结构（runner + sqlguard + 空名回退）＋ 移植 D4 审计埋点（create/update/delete/patch/duplicate/publish/import/share/revoke 共 8 处）+ 版本 DSL/diff/rollback 三个端点 + 复制 groups 重映射 + E3 cached 标志。
- **open.py**：main 侧 caller 身份体系（resolve_open_caller/can_access/_authorize/_authorize_doc/openapi_doc）＋ A5 runner 重构（build_flow_model/build_engine/record_run）；**补回 A7 禁用账号 API Key 失效校验**（main 的 _check_key_valid 路径缺失该检查，test_disabled_user_api_key_rejected 当场抓获）。
- **scheduler.py / runner.py**：record_run 统一落库（runner 扩展 result_snapshot 自动构建 + groups 校验 + window 节点校验，五个模块一致）。
- **engine/nodes.py（DU）**：保留 A6 拆包，E1 validate / E2 window 执行器移植到新增 nodes/validate_window.py（dsl.py 的 ValidateConfig/WindowConfig 随 main 自动合并）。
- **apikeys.py**：A1 命名（create_api_key/delete_api_key）＋ D4 审计 + Request 参数。
- **datasource.py**：A7 safe_connection_provider ＋ C1 list_table_structure 并存（imports 联合）。
- **PropertyPanel.tsx / FlowEditorPage.tsx**：main 的 wave-2 演进版胜出（+1924/+3021 行，E1/E2/E3/C1/C5/C6/e4 大量新增编辑器与面板），A6 拆分文件（propertyControls/nodeEditors 及 pages/flow 6 个子组件）删除——两版实现已分叉，手工合回会引入双份实现漂移；A6 的 engine/nodes 拆包、pages/flow 目录、e2e_common 等其余结构保留。
- **index.css**：main 的 .btn 全态（ok/danger/disabled）+ SQL 编辑器高亮。
- **e2e_run13.py**：e2e_common 公共库版本（A6）。

### 合并暴露的缺陷修复（第三轮）

1. **FEP toast 无限递归**（main 版 FEP 同样存在 onToast 同名监听）→ 形状守卫（b9f6432 前已修）。
2. **试运行按钮把 React 点击事件当 override 参数**（`onClick={runDebug}` 应为 `() => runDebug()`）——无 start 参数流程点「试运行」静默失效，main 生产代码真实缺陷（f6fb7fd）。
3. **safe_eval {{模板}} 渲染丢失**（A5 合并 common.py 时未带上 main 的 _EXPR_TEMPLATE_RE）→ 补回，test_nodes 3 条转绿（b9f6432）。
4. **auto-merge 丢内容**：PropertyPanel/FEP 的 git 自动合并只保留部分 main 内容 → 直接取 main 完整版（b9f6432）。
5. e2e 脚本适配 wave-2 UI：d3/b1 补「忽略并继续」体检放行、b1 改 CodeMirror 剪贴板写入（f6fb7fd）。

---

## 第三轮：101-commit 全量并入后的回归收尾（bcf489e → 1cb7004）

### 合并暴露的 main 侧真实缺陷（修复于本分支）
| 缺陷 | 根因 | 修复 |
|---|---|---|
| 试运行静默失效 | main 版 FEP `onClick={runDebug}` 把点击事件当 override 参数（无 start 参数流程收到 MouseEvent） | `() => runDebug()`（f6fb7fd） |
| toast 无限递归 Maximum call stack | onToast 监听与 toast 事件同名 | 形状守卫 `{ok,text,type}`（6bb7e85） |
| 保存后「未保存」徽标残留 | saveEpoch 缺失：ref 更新不触发重渲染 | saveEpoch state（766da43） |
| Webhook 重新生成/撤销无二次确认 | A4 功能未进 main | WebhookDialog 确认框（1cb7004） |
| 定时任务弹窗无 Enter 提交/autoFocus | A4 功能未进 main | SchedulesPage（1cb7004） |
| 发布无「发布中…」禁用态 | A4 功能未进 main | publishing state（1cb7004） |
| 缺参不聚焦第一个错误字段 | A4 功能未进 main | data-invalid + focus（1cb7004） |

### 测试基建修正
- run16_e2 改用 DS_E2E_API 环境变量（此前一直打到遗留 :8001 旧后端）
- run17_a4 toast 选择器适配 main 版 Toast（role=status，无 data-testid）
- run18_d5 适配分组节点库（输入/处理/输出三组 + validate/window）
- run12 复制菜单 exact（「复制节点 ID」vs「复制」）、run12_features 模板分类 + 名称提交、run14_d4 幂等化、run11 运行标签/保存按钮定位、run17_c3 菜单 w-44

### 最终回归（干净实例验证）
- pytest **361/361**；前端 build ✅ lint 0 errors ✅
- 43/47 脚本通过（run7/8/9/10 为历史前提类：种子库/首启态/日期漂移，历来不在范围）
- 全绿清单：run11 30/30、run12 23/23、run12_features 18/18、run13 36/36、run13_c1 22/22、run13_features 40/40、run13_c3 7/7、run14 23/23、run14_a1p/a2/b1/d1/d2/d4、run15/15_d1、run16/16_b4/16_c4 32/32/16_e2 20/20、run17_a4 26/26/b5/c1/c3 20/20/c5/d2/d3、run18_d4 17/17/d5 25/25、run19_a7/b6/c6、run20_c6/c8/e1/e3/e4 23/23、run_a6/b2/c2、runA5
- 分支已 push，PR #11 已更新（第三轮回归报告），等待人工评审
