# AFFiNE 借鉴总报告（收尾合并版）

> 收尾卡：t_ef7365cc（AFFiNE-E）｜2026-08-10
> 合并来源：4 张分析子卡（均已达标验收，12/10/12/12 条，四要素齐备，证据 ≥3 条）
> - A1 画布：t_9c40140c → `docs/affine-画布-分析.md`（分支 data/t_9c40140c-affine-a1-edgeless @4e88f79）
> - A2 UI：t_3db258b9 → `docs/affine-ui-分析.md`（分支 data/t_3db258b9-affine-a2-ui @2653444）
> - A3 操作：t_6849d822 → `docs/affine-操作-分析.md`（分支 data/t_6849d822-affine-a3 @984097c）
> - A4 交互：t_265b8bb8 → `docs/affine-交互-分析.md`（分支 data/t_265b8bb8-affine-a4 @e5a873c）
> 取证方式：CDP 实机驱动 AFFiNE v0.27.3（Electron, macOS arm64）+ DOM computed style + OCR 截图双轨
> 去重合并：原始 44 条建议 → 去重（⌘K 面板×2、hover 快捷条×3、便签折叠×2、空态引导×3、列表行密度×2、主题/设置、图标化×2、动画规范×2 等）→ 24 条
> 批次约定：下一轮为 Run19（AFFiNE 借鉴批），子批次：画布批（uia*）/ UI 批（uib*）/ 交互批（uic*）/ 后端批（a1*）

---

## 一、高价值（已建孙级实施卡，卡号见各条「实施卡」标注）

### H1 全局 ⌘K 命令面板（搜索 + 导航 + 动作一体）
- 来源：A2-3 + A3-1（去重合并）｜证据：cmdk-quick-search 640×490 实测、Recent/Navigation/设置三段过滤、Escape 关闭
- 现象：⌘K 从任意页面唤起统一面板——搜文档/跳页面/执行命令（切主题、新建、进设置）一个输入框搞定，每项右侧 kbd 提示。
- DataSail 现状：F2 仅画布节点搜索（FlowEditorPage.tsx:444，`nodeSearchActive` 让位机制已存在）；Ctrl+/ 快捷键表只读（FlowCanvas.tsx:1761）；⌘K 键位空闲。
- 方案：新建 `frontend/src/components/CommandPalette.tsx`（复用 components/ui.tsx Modal+Input）；App.tsx 挂 ⌘/Ctrl+K 全局监听；三类结果：①节点（复用 F2 逻辑）②导航（NAV，App.tsx:152）③命令（新建流程/适应画布/切主题/发布）；动作项带 kbd 提示（index.css:231），ds-pop 入场，编辑器内与 F2 互斥。
- 价值：高（10+ 页面后导航刚需，一个键覆盖三类高频动作）｜成本：中（F2 骨架已存在，主要是命令注册表）
- **实施卡：t_c65afd62（uic1）**

### H2 节点类型就地转换（`/` 斜杠菜单 + 右键「转换为…」）
- 来源：A4-1 + A4-8（去重合并）｜证据：斜杠菜单截图 a4-11/a4-36、drag-handle shadow DOM
- 现象：AFFiNE 行首 `/` 弹块类型菜单（图标+描述+即输即滤），右键菜单也有 Turn into；换类型不删块，内容保留。
- DataSail 现状：节点类型固定，换类型只能删了重建（NodePalette 拖入新节点）；types.ts:387 NODE_META 已备全类型元数据（label/color/description）；右键菜单 FlowCanvas.tsx:1156 无「转换为」。
- 方案：FlowCanvas.tsx 选中节点按 `/` 弹类型菜单（按 NODE_META 输入/处理/输出分组，一级平铺不嵌套）；右键菜单加「转换为…」；转换保留 node id 与连线，仅换 data.nodeType + 重置不兼容 config；150ms 过渡（--dur-fast）。
- 价值：高（「换类型不删节点」是画布高频诉求）｜成本：中（config 迁移是主要工作，建议相近类型试点）
- **实施卡：t_fe09a657（uia1）**

### H3 节点/便签 hover 快捷操作条（就近操作，免右键）
- 来源：A1-4 + A3-7 + A4-2（三卡合并去重）｜证据：edgeless-note-selected.png 四钮浮条、段落 hover 出 `+`/`⋯` 按钮（trarl2e 实测）
- 现象：AFFiNE 选中便签头部浮出折叠/查看/信息/复制链接 4 钮；段落 hover 左侧即出 + 与 ⋯——元素级操作就近呈现，不占常驻空间。
- DataSail 现状：节点操作全走右键菜单（FlowCanvas.tsx:1156-1190）或选中后键盘；便签（FlowNodeCard.tsx:194-228）无浮条；列表行（FlowsPage.tsx:622-640）已有 group-hover 但操作入口只有 ⋮。
- 方案：FlowNodeCard hover 右上角浮 2-3 个 24px 图标钮（复制/断开/删除，复用 copySelection/deleteSelected）；便签选中浮条：折叠/复制/改色（循环 NOTE_COLORS）/删除；列表行 ⋮ 拆出「⋮ + 复制」两钮；删除钮 hover 红色警示；与 React Flow 选中态、nodesDraggable 区分。
- 价值：中高（高频操作少一次点击，「文字变图标」观感来源）｜成本：低中（纯前端 overlay 组件）
- **实施卡：t_6908316a（uia2）**

### H4 画布体验小件批（首次提示 + 空格平移 + 缩放收起 + 背景三档）
- 来源：A1-1 + A1-2 + A1-5 + A1-8（画布卡四项合并为一张卡）｜证据：edgeless-canvas-operation-hint.png OCR、AFFINE-EDGELESS-ZOOM-TOOLBAR-WIDGET 36×36 收起钮、.edgeless-background 13px 点阵 computed style
- 现象：AFFiNE 首次进画布显示「hold space for panning / cmd+scroll zooming」提示条；缩放条收成 36px 小圆钮悬停展开；背景是克制点阵。
- DataSail 现状：无首次引导（快捷键只藏 Ctrl+/ 面板）；panOnDrag=[1,2] 中/右键平移（FlowCanvas.tsx:1691）mac 触控板只有双指滚动一条路；CustomControls 常驻 180px+（FlowCanvasOverlays.tsx:10-56）；背景双层线+点不可配（FlowCanvas.tsx:1695-1696）。
- 方案：① 首次挂载 localStorage 提示气泡（6-8s + 不再提示）② `panActivationKeyCode="Space"` 空格平移 + 快捷键面板补行（:1788-1795）③ 缩放控件自动收起为百分比圆钮（默认开，设置页 S1 加开关持久化 prefs）④ 背景「点阵/网格/无」三档默认点阵（设置页 S1 下拉）。
- 价值：中高（新用户上手成本 + mac 触控板平移 + 屏幕占比红线）｜成本：低（全部 ~200 行纯前端）
- **实施卡：t_f11201fe（uia3）**

### H5 亮/暗主题三档切换 + 设置页左分组导航
- 来源：A2-1 + A2-2（合并）｜证据：截图 02/03 亮暗对比、设置弹窗 900×680 左 225px 分组导航右内容区 computed style
- 现象：AFFiNE 设置页 Appearance 提供 System/Light/Dark 三档，令牌级切换无闪烁；设置页左分组导航右内容区，20+ 项设置不滚动深渊。
- DataSail 现状：index.css:14 写死 color-scheme: dark，全站仅深色令牌，无亮色覆盖层；SettingsPage.tsx 单列卡片堆叠无分组；roadmap P2 已列浅色主题（前置：硬编码色值收敛为语义 token）。
- 方案：① index.css 增 `html[data-theme="light"]` 覆盖层（--bg0~bg3/--text/--border + 阴影透明度降 0.15-0.25），硬编码 `bg-[#1e1e22]` 类收敛为 token（roadmap #6 前置）② SettingsPage 外观卡 Segmented 三档 + localStorage 持久化 + App.tsx 启动读取与 matchMedia 监听 ③ React Flow 画布补亮色覆盖（index.css:953 附近）④ SettingsPage 左右分栏（左 200px 分组：账号/外观/默认配置/安全，md 断点折叠 Segmented；Modal 加 width 透传 + max-w 防溢出）。
- 价值：高（「好看」第一感知维度，AFFiNE 亮色为默认主视觉）｜成本：中（集中在 index.css + 一个设置页）
- **实施卡：t_f847fe18（uib1）**

### H6 删除走软删除 + 回收站恢复（数据安全）
- 来源：A3-5｜证据：trash-page → "Deleted docs will appear here." 实测
- 现象：AFFiNE 删除进 Trash 可恢复，删除不是终点。
- DataSail 现状：归档是软标记可恢复（FlowsPage archived filter 已有完整实现）；但「删除」是硬删——backend/app/routers/flows.py:117 `delete_flow` 直接 `db.delete + commit`，删了即永久丢失。
- 方案：Flow 表加 `deleted_at`；delete_flow 改软删；列表默认过滤；新增回收站视图（deleted_at 倒序 + 恢复/彻底删除）；前端复用 archived 的 UI 模式（FlowsPage）；引用已软删流程的语义按 404 处理（沿用越权 404 策略）。
- 价值：高（误删 N 天流程不可找回是数据安全事故高发点）｜成本：中（后端字段+端点 + 前端复用 archived 模式）
- **实施卡：t_7a5a7e67（a1engine）**

---

## 二、中价值（建议 Run19 后续批，NEXT 续链卡 t_7436c389 视进度补发）

### M1 列表行信息密度：双时间戳 + 首段摘要 + hover 显式操作钮
- 来源：A2-4 + A3-3 + A3-2（去重合并）｜证据：doc-list-item 42px 行 + "2m ago | 1m ago" 双时间 + 首段预览
- 文件：frontend/src/pages/FlowsPage.tsx（:50-58 formatTime、:622-640 hover、:648 单时间）、frontend/src/lib/（formatTime 挪共享）
- 方案：行尾「创建 x · 更新 y」双时间（created_at/updated_at 后端已存，纯展示）；摘要取 description 缺省用 nodes.length 自动摘要；⋮ 拆出复制钮。
- 价值：中高（列表页扫读效率）｜成本：低

### M2 编辑器右栏 tab 体系（属性 / 运行日志 / 检查项）
- 来源：A2-8｜证据：sidebar-tab-* 24×24 五 tab + 319px 侧栏实测
- 文件：frontend/src/pages/flow/FlowEditorPage.tsx（panelOpen 开关区）、frontend/src/components/PropertyPanel.tsx、RunDetailDrawer.tsx
- 方案：属性面板区升级为右栏 tab 容器（24px 图标+tooltip，点开 280-320px），日志/体检不再另开弹窗；panelOpen = 收起全部 tab。
- 价值：中高（编辑器信息组织）｜成本：中

### M3 试运行结果分栏（画布 + 结果并排）
- 来源：A3-6｜证据：split-view-label → split-view-panel 实测
- 文件：frontend/src/pages/flow/FlowEditorPage.tsx（试运行面板区）
- 方案：抽屉改「右侧可折叠分栏」（画布左、结果右、拖分隔条），或固定分栏模式开关；React Flow fitView 对容器 resize 已支持。
- 价值：中（改画布看结果来回切是试运行高频摩擦）｜成本：中

### M4 便签增强：折叠 + 宽度自适应/缩放联动
- 来源：A1-3 + A1-6 + A4-12（去重合并）｜证据：edgeless-note-clip-container 高度 1411→0→238 实测
- 文件：frontend/src/components/FlowNodeCard.tsx（:194-228 note 分支）、frontend/src/lib/dsl.ts（config 扩展）、types.ts:405 note
- 方案：标题条加折叠钮（复用分组 chevron 交互 FlowCanvas.tsx:1874-1878），折叠态 36px 窄条；宽度 176→可配置（默认 224）；zoom<0.7 字号升档（NOTE_FONT_SIZES 已有）。
- 价值：中（便签是注释场景主力）｜成本：低中

### M5 图标化：便签 emoji 图标 + 节点库图标列表
- 来源：A4-4 + A4-11（去重合并）｜证据：heading-icon-1/2 testid + Add icon OCR（a4-03/04/07）
- 文件：frontend/src/components/FlowNodeCard.tsx、NodePalette.tsx（纯文字条目）、PropertyPanel.tsx（图标字段）
- 方案：便签属性面板加「图标」字段（预设 12 emoji + 自定义），画布左上角渲染 16px；NodePalette 每条加 NODE_ICONS 小图标（16px）。
- 价值：中（低成本高观感，直接回应「挺好看了」）｜成本：低

### M6 `@` 提及式字段补全（表达式输入）
- 来源：A4-3｜证据：@ 提及菜单截图 a4-16
- 文件：frontend/src/components/PropertyPanel.tsx（transform 表达式框）、DSL 解析层（{{列名}} 占位校验）
- 方案：表达式框输入 `@` 弹上游字段列表（上游 schema 已有提示能力），选中插入 `{{列名}}`；若 DSL 语法已定先做只读提示降级。
- 价值：中（C6 表达式引用真实痛点）｜成本：中（可降级为低）

### M7 空态引导规范：模板徽章行 + 内联命令提示 + action 补齐
- 来源：A2-6 + A2-10 + A4-7 + A3-4（去重合并）｜证据：starter-bar 胶囊徽章、空段落 "Type '/' for commands" DOM 实测
- 文件：frontend/src/components/EmptyState.tsx、frontend/src/pages/flow/FlowEditorPage.tsx（空画布引导 :1925）、各页 bare 空行（ApiKeys/Schedules/Monitor/Docs）
- 方案：空画布 EmptyState action 区扩展徽章行（模板入口/导入 .flow.json/查看示例）；表达式框 placeholder 改「输入 @ 引用字段」；所有 bare 空行补最小 action（「去创建」链接钮）。
- 价值：中（功能发现率 + 空态专业度检查点）｜成本：低

### M8 标签 Tags 整理维度（星标之外的第二维度）
- 来源：A3-9｜证据：navigation-panel-bar-add-tag-button 内联创建「测试标签」实测
- 文件：backend（Flow 表 tags JSON 字段 + 列表 filter）、frontend/src/pages/FlowsPage.tsx（标签 chip + 筛选）
- 方案：Flow 加 tags 字段，列表标题旁标签 chip + 内联创建（+ 即输入即回车即创建）；先做后端正式版，不做 localStorage 过渡。
- 价值：中（流程多了之后多分类是真实需求）｜成本：中高（涉及后端 schema，排期靠后）

### M9 弹窗阴影柔和化 + 动效克制（glow 收敛）
- 来源：A2-9 + A4-10（去重合并）｜证据：设置弹窗双层柔和灰阴影（0 0 30px rgba(75,75,75,.2)+0 0 4px rgba(75,75,75,.3)）computed style
- 文件：frontend/src/components/ui.tsx（:385 Modal 阴影 0 32px 80px rgba(0,0,0,.7) 偏重）、frontend/src/index.css（:86-94 阴影体系、:375 .btn-primary:hover glow）
- 方案：Modal/抽屉阴影改分层灰（降黑透明度，亮色主题自动转灰与 H5 联动）；彩色 glow 仅保留运行中/选中状态语义，普通 hover 改 border-strong。
- 价值：中（光影层次是「漂亮」的重要构成）｜成本：低

### M10 图标尺寸阶梯令牌
- 来源：A2-7｜证据：侧栏 20×20 / header 24×24 / 工具 14px 三级实测
- 文件：frontend/src/index.css（新增 --icon-nav:16px/--icon-action:20px/--icon-tool:14px/--icon-hotzone:24px）、App.tsx:58、DashboardPage.tsx:50、FlowEditorPage.tsx:2685
- 方案：四处硬编码尺寸收口为令牌引用；导航 15→16px、标题区热区补 24px。
- 价值：中（一致性是「合格→漂亮」捷径）｜成本：低

### M11 导航信息架构：管理员项折叠 + 常驻搜索框
- 来源：A2-5｜证据：侧栏 248px 分组 + 常驻搜索框 196×30 + 空态文案实测
- 文件：frontend/src/App.tsx:152（顶部导航 9 入口）、:222（inEditor 隐藏）
- 方案：管理员项（用户管理/审计日志）收进「更多 ▾」折叠组；列表页补常驻搜索框（缺的页面）；搜索框兼作 ⌘K 入口提示（与 H1 联动）。
- 价值：中（导航收敛 + 搜索可达性）｜成本：低中

### M12 节点库「常用」区 + 分组
- 来源：A1-7｜证据：EDGELESS-TOOLBAR-WIDGET 快捷/高级两组 + 翻页实测
- 文件：frontend/src/components/NodePalette.tsx（平铺 12+ 类）
- 方案：顶部「常用」一行（最近添加 4 类，localStorage 记频次）+ 分隔线，其余按 NODE_META 分类折叠；不做分页。
- 价值：中低（省高频 1-2 秒）｜成本：低

### M13 保存时机反馈（「保存中…」→「已保存」）
- 来源：A3-8｜证据：AFFiNE Syncing/Saved 状态条实测；DataSail F3 自动保存已对齐（FlowEditorPage.tsx:387-441 9s 防抖）
- 文件：frontend/src/pages/flow/FlowEditorPage.tsx（标题栏徽标 :1091-1107、autoSave 函数）
- 方案：自动保存触发瞬间标题栏闪「保存中…」→「已保存」，让 9s 防抖可见。
- 价值：低中（行为已对齐只差感知层）｜成本：极低（~5 行）

---

## 三、低价值 / 远期（暂不做，进 roadmap 观察）

| # | 条目 | 来源 | 说明 | 文件 |
|---|---|---|---|---|
| L1 | Share 菜单快捷键提示（⌘⇧C 复制链接） | A3-10 | 分享频率不高，但复制链接是固定动作；与 H1 命令面板联动时顺带做 | FlowEditorPage.tsx:1088-1096、ShareDialog.tsx |
| L2 | 导入入口下沉编辑器标题栏 | A3-12 | .flow.json 专有格式不扩格式，只学「入口常驻」 | FlowEditorPage.tsx:811 文件操作组 |
| L3 | 数据预览多视图（Table｜Cards） | A4-6 | 预览形态切换锦上添花，卡片视图少量字段场景有用 | RunDetailDrawer.tsx / ChartView.tsx |
| L4 | 画布概览视图（轻量 page↔edgeless 借鉴） | A4-5 | 仅「画布↔概览」轻量版（迷你图+节点清单），完整双形态不做 | FlowCanvas.tsx（MiniMap 数据源） |
| L5 | AI 生成块助手（表达式/JSON 编辑器 AI 按钮） | A4-9 | 依赖 LLM 接入平台级决策；若后端接 LLM 最小切入 JsonEditor | JsonEditor.tsx |

## 四、已对齐 / DataSail 领先项（确认无需动）

1. 缩放百分比 + 预设档（A1-9）：CustomControls 常显百分比 + 50%/100%/适应画布（FlowCanvasOverlays.tsx:25-56）
2. 双击交互（A1-10）：P0-3 双击节点 1:1 聚焦 / 空白适应画布（FlowCanvas.tsx:764+）
3. 小地图（A1-11）：**DataSail 领先**（AFFiNE 无 minimap，CDP 检索命中 0）——保留作卖点，可微调视口矩形高亮
4. 框选与选中态（A1-12）：UI-T6 框选虚线框 + ds-node-select 光晕，视觉反馈优于 AFFiNE
5. 自动保存（A3-8）：F3 9s 防抖 + 失败重试 + 未保存/已保存徽标，机制上不输 AFFiNE（只差「保存中」感知，见 M13）
6. 右键菜单基础（A4-8）：复制/删除/断开/复制ID 已完善，只差「转换为」（见 H2）
7. 空画布引导（A3-4/A2-6）：已有模板库 + 引导光晕（FlowEditorPage.tsx:1925 C3），只差徽章行（见 M7）

## 五、不建议学清单（4 卡红线汇总，共 26 项去重后 19 组）

| AFFiNE 特性 | 来源 | 不学原因 |
|---|---|---|
| AI 全家桶（Start With AI / Intelligence 侧栏 / ai-chat / onboarding 卡片矩阵） | A2/A3/A4 | 无 AI 后端，空壳 UI |
| Edgeless 无限画布 + 页面↔画布双模式 | A1/A2/A3/A4 | DataSail 本体即画布工具，双形态方向性漂移 |
| 数据库块体系（列类型/关系/视图联动/多视图） | A1/A4 | 数据模型完全不同（DSL 数据流，无持久化表结构） |
| 完整 split-view / 多视图 tab 体系 | A3 | 需重构编辑器容器 + React Flow 多实例，成本极高 |
| 完整多标签工作台（URL 级 workbench-tab） | A3 | 信息架构级变更；chip 条轻量版可议（M 批观察） |
| 斜杠菜单二级分组（Other Headings 嵌套） | A4 | 节点类型十余种，一级平铺即可，嵌套违背「不复杂化」红线 |
| 块级胶囊化 @ 引用（语法层 chip 对象） | A4 | DSL 表达式已定型；只取提示层（M6 降级版） |
| @ 提及 / 双向链接（文档图特性） | A3 | 流程编辑器无对应语义 |
| 块级拖拽手柄（段落重排） | A3 | 自由画布 React Flow 拖拽原生支持，对位方案是 H3 |
| 自由绘图/手绘/激光笔/思维导图工具 | A1 | 与节点画布语义重叠，功能堆叠 |
| 嵌入同步文档（edgeless-embed-synced-doc） | A1 | 无文档体系，无从映射 |
| Frame 演示模式 | A1 | 已有分组承担视觉组织；演示用截图导出+外部工具 |
| 工具栏分页翻页 | A1 | F2 搜索 + 常用区覆盖 |
| 画布富媒体块（视频/网页嵌入） | A1 | 无内容消费场景，增加渲染复杂度与安全面 |
| 缩放物理手感（越界缓动/弹性回弹） | A1 | 工具型画布，180ms 过渡已够用 |
| 侧栏噪声背景 / 半透明 UI / 窗口圆角开关 | A2 | 桌面端花活，主题矩阵翻倍 |
| 40+ 语言切换 / 外部字体栈（Inter 等） | A2/A3 | 中文团队、系统栈决策正确 |
| 秒级完整时间戳副行 | A2 | 相对时间更轻（DataSail 已实现） |
| 全屏遮罩居中浮层做普通列表操作 | A2 | 中型工具列表操作就地完成（抽屉/行内编辑） |
| Journals（日历日记） | A3 | 文档型产品日期整理流，场景不符 |

## 六、证据与素材索引（合并汇总）

- 截图：A1 `docs/screenshots/affine-a1/`（4 张）；A2 `docs/affine-ui-证据/01~05.png`；A3 `/tmp/a3-newdoc.png`、`/tmp/a3-splitview.png`（父卡素材 affine-ref/03-editor.png）；A4 `docs/affine-evidence/a4-11/16/17/19/21/36/39.png`（7 张）
- 关键 DOM 证据：cmdk-quick-search / sidebar-tab-* / doc-list-item / edgeless-note-* / EDGELESS-TOOLBAR-WIDGET / AFFINE-EDGELESS-ZOOM-TOOLBAR-WIDGET / drag-handle-widget / database-view-button.selected / switch-page-mode-button / starter-bar / workbench-tab / split-view-panel / trash-page / navigation-panel-bar-add-tag-button / local-share-menu
- 取证工具链：affine-ref/cdp.py（裸 CDP）+ affine-ref/ocr.swift（Vision OCR），用法见父卡 affine-ref/README.md
- 环境限制备忘：CDP Page.captureScreenshot 偶发超时（窗口合成冻结），截图以 screencapture + OCR 兜底

## 七、批次归属建议（Run19 AFFiNE 借鉴批）

- 画布批（uia1-uia7）：H2/H3/H4 + M4/M5/M6/M12
- UI 批（uib1-uib6）：H5 + M1/M2/M7/M9/M10/M11
- 交互批（uic1-uic6）：H1 + M3/M13
- 后端批（a1engine/a1p0/a1base）：H6 + M8
- 远期：L1-L5（进 roadmap）
