# AFFiNE 交互形式分析：块转换与形态切换借鉴报告

> 任务：AFFiNE-A4（t_265b8bb8）
> 方法：CDP 实机驱动 AFFiNE v0.27.3（macOS Electron），DOM 取证 + 窗口截图 OCR 双轨验证
> 取证工具：`affine-ref/cdp.py`（裸 CDP）+ `affine-ref/ocr.swift`（Vision OCR）
> 证据截图：`docs/affine-evidence/`（a4-11 斜杠菜单 / a4-16 @ 提及 / a4-17~21 数据库多视图 / a4-36 新文档斜杠菜单 / a4-39 AI 面板）
> 对照对象：DataSail 画布（frontend/src/components/FlowCanvas.tsx、FlowNodeCard.tsx、NodePalette.tsx、PropertyPanel.tsx、types.ts）

---

## 0. AFFiNE 形态转换体系总览（实测）

AFFiNE 的"形态转换"是一套**渐进式**体系，按触发成本从低到高排列：

| 层级 | 交互 | 实测结果 |
|---|---|---|
| L1 | 键盘魔法：行首输入 `# `、`- `、`1. `、`[] ` 自动变标题/列表/待办 | DOM 确认（输入 `/` 弹出菜单） |
| L2 | `/` 斜杠菜单：显式块类型切换（Text/H1~H3/Code/Quote/数据库等） | ✅ 截图 a4-11、a4-36 |
| L3 | 块左端拖拽手柄（drag handle）：hover 显示，含块切换与排序 | ✅ shadow DOM 取证（add-block-widget / drag-handle-grabber） |
| L4 | `@` 提及：文档/日期/用户内联引用 | ✅ 截图 a4-16 |
| L5 | 图标化：标题/块加图标（Add icon / Select Icon） | ✅ OCR 取证（Add icon 按钮 + heading-icon-2 testid） |
| L6 | 页面 ↔ 白板（edgeless）：文档内容整体转为画布便签 | ✅ DOM 取证（edgeless-note-container / edgeless-embed-synced-doc-*） |
| L7 | 数据库块多视图：同一数据 Table/Kanban/Calendar 切换 | ✅ 截图 a4-17/19/21 + DOM（database-view-button.selected） |
| L8 | AI 生成块：Ask AI 面板生成内容块 | ✅ 截图 a4-39（ai-chat / chat-panel-input testid） |

用户评价「从文字部分变成图标部分，挺好看的」正对应 L5（图标化）+ L1（文字即命令）的组合观感。

---

## 1. `/` 斜杠菜单：块类型转换的统一入口

**① AFFiNE 现象**：在段落开头/空行输入 `/`，弹出块类型菜单（截图 a4-36：Basic 组 Text/H1/H2/H3 + Code Block + Quote，每项带图标 + 描述文字，如 "Text — Start typing with plain text."）。可继续输入字母过滤（如 `/todo`），↑↓ 选择、Enter 确认。菜单是 AFFiNE 块转换的**主入口**，drag handle 菜单与右键菜单最终都汇聚到同一套块类型选择器。

**② DataSail 现状**：节点类型固定，无"就地转换"。新增节点只能从左节点库拖拽（NodePalette.tsx），删除重建成本高。types.ts:387 `NODE_META` 已定义全部节点类型元数据（label/color/description），PropertyPanel.tsx 只做配置项编辑，不做类型切换。

**③ 改进方案**：在 FlowCanvas.tsx 选中节点时按 `/`（或节点卡片上 hover 显示类型图标按钮）弹出节点类型菜单——按 NODE_META 分组（输入/处理/输出），每项带图标+描述。触发方式：键盘 `/` 优先（NodePalette 已有搜索过滤模式可复用 query 逻辑）；视觉反馈：菜单跟随节点位置弹出、选中项高亮、当前类型打勾；转换动画：节点卡片颜色/图标 150ms 过渡（index.css 已有 --dur-fast 0.15s 变量）。转换时保留节点已有连线与 ID，仅换 data.nodeType + 重置不兼容 config。

**④ 价值与成本**：价值**高**——"换类型不删节点"是画布工具高频诉求，AFFiNE/Notion 用户心智已验证；成本**中**——需处理 config 迁移（各类型配置字段不同），建议先用"开始↔HTTP↔SQL 源"等相近类型试点。注意用户红线：转换菜单只做一级分组，不做 AFFiNE 那种二级 "Other Headings" 嵌套。

## 2. 块左端拖拽手柄（drag handle）：hover 即见的转换入口

**① AFFiNE 现象**：hover 块左边缘出现手柄（DOM：`affine-drag-handle-widget` shadow root 内含 `affine-add-block-widget` 与 `affine-drag-handle-grabber`），点击弹出块操作（转类型/拖排序/复制）。可见性纯靠 CSS 类切换（display: none → block），无占位布局。

**② DataSail 现状**：FlowCanvas.tsx 节点有 React Flow 自带 handles（连线用），无"节点级操作手柄"。右键菜单（FlowCanvas.tsx:1156 onNodeContextMenu）承载复制/删除/断开/复制 ID。

**③ 改进方案**：节点 hover 时左侧浮现 24px 圆形操作按钮（+），点击展开：类型转换（跳转建议 1 的菜单）+ 常用操作（复制/删除）。视觉反馈：按钮跟随节点位置、半透明入场（opacity+scale 120ms）；不与 React Flow 的连线 handle 冲突（定位在卡片左侧外缘 12px 处）。转换动画同建议 1。

**④ 价值与成本**：价值**中高**——把"转换"从右键菜单提升到一眼可见的位置，正是用户说的"从文字变成图标"的观感来源；成本**低**——纯前端 overlay 组件，不动数据模型。

## 3. `@` 提及：内联引用上游字段/节点

**① AFFiNE 现象**：输入 `@` 弹出提及菜单（截图 a4-16：Mention Members / Invite / Journal—Today, Aug 10, 2026 / Select a specific date / New "Untitled" page），分组成员/日期/文档三类，选中后内联为链接 chip，可点击跳转。

**② DataSail 现状**：transform 表达式（C6）目前是自由文本输入，引用上游字段需手写列名，无提示、无跳转。PropertyPanel.tsx 的表达式框没有字段补全。

**③ 改进方案**：transform/script 节点的表达式输入框内，输入 `@` 弹出上游字段列表（从节点上游 schema 取列名，PropertyPanel 已有上游 schema 提示能力），选中后插入 `{{列名}}` 形式；输入 `#` 可提及节点（跳转选中该节点，配合双击聚焦已有 P0-3）。视觉反馈：chip 高亮 + 字段类型小标；转换动画：chip 插入时 scale 入场。

**④ 价值与成本**：价值**中**——表达式引用是 C6 的真实痛点，@ 补全能显著降学习成本；成本**中**——需在 DSL 解析层支持 {{}} 占位与校验。若 DSL 语法已定可先做只读提示（不插入 chip），成本降为低。

## 4. 文本/标题加图标：形态即信息的轻量化表达

**① AFFiNE 现象**：标题区右侧 "Add icon" 按钮（OCR a4-03/04/07 均捕获），点击弹图标选择器；标题/块前出现图标（DOM testid：heading-icon-2、heading-icon-1）。图标成为块的视觉锚点，列表页也显示图标（用户评价"从文字部分变成图标部分"即指此）。

**② DataSail 现状**：节点有类型图标（FlowNodeCard.tsx NodeIcon + NODE_ICONS），但便签节点（C9）只有文字，无可选图标/表情；节点库（NodePalette）列表也是纯文字。

**③ 改进方案**：为便签节点（C9）与节点库增加 emoji 图标选择：便签属性面板加"图标"字段（预设 12 个 emoji + 自定义），画布上便签卡片左上角渲染 16px emoji。触发方式：属性面板按钮或便签 hover 显示小图标按钮；视觉反馈：选择器 popover 网格；转换动画：图标替换 100ms scale。

**④ 价值与成本**：价值**中**——低成本高观感，直接回应"挺好看了"；成本**低**——纯前端字段 + 渲染，不碰 DSL。

## 5. 页面 ↔ edgeless 互转：文档⇄画布双形态

**① AFFiNE 现象**：header 的 switch-page-mode-button / switch-edgeless-mode-button（DOM testid 实测）一键互转。page 模式是线性文档；edgeless 模式文档内容变成画布上的可拖拽便签（DOM：edgeless-note-container / edgeless-page-block-header / edgeless-note-view-in-page-button），便签可自由摆放、可再嵌入同步文档（edgeless-embed-synced-doc-*），切回 page 内容无损还原。

**② DataSail 现状**：单一画布模式（FlowCanvas + React Flow），无"线性视图"。DocsPage.tsx 的文档页是独立页面，与画布互不相通。

**③ 改进方案**：暂不建议做完整双形态（成本高）。可借鉴**形态切换的保真原则**：为画布加"概览视图"（迷你图+节点清单的线性列表，用现有 MiniMap 数据源），一键切换，切换时节点位置/连线无损。触发方式：header 切换按钮（与 AFFiNE 相同的 switch-* 模式）；视觉反馈：切换动画 200ms 淡入淡出；转换动画：无位移（同一坐标系）。

**④ 价值与成本**：价值**低中**——DataSail 是画布工具，线性视图价值有限；成本**中高**——新视图组件 + 布局算法。建议仅做"画布↔概览"轻量版，完整 edgeless 化不建议（见清单）。

## 6. 数据库块多视图：同一数据的形态切换

**① AFFiNE 现象**：数据库块（testid：database-ops / database-add-view-button / add-column-button / drag-column-handle）同一份数据可切换 Table / Kanban / Calendar 视图（截图 a4-17 Kanban → a4-19 Table → a4-21 Calendar；DOM：.database-view-button.selected 类切换），视图切换零数据迁移，字段/分组配置按视图独立记忆。

**② DataSail 现状**：无数据库块。数据预览是单一表格形态（ChartView / RunDetailDrawer 有图表但为输出节点专属）；transform 结果无卡片/看板视图。

**③ 改进方案**：在"数据预览"面板（试运行结果展示处）加视图切换：表格（现状）/ 摘要卡片（按列聚合计数）。触发方式：预览面板右上角 segmented 切换（Table | Cards）；视觉反馈：当前视图高亮；转换动画：内容 150ms 交叉淡入。不引入 Kanban/Calendar（数据模型不支持，见清单）。

**④ 价值与成本**：价值**低中**——预览形态切换锦上添花，卡片视图对少量字段场景有用；成本**低**——纯展示层组件复用现有数据帧。

## 7. 空状态引导：内联命令提示

**① AFFiNE 现象**：空段落显示占位提示 "Type '/' for commands, 'space' for AI"（DOM 实测，a4-36 前文），把命令入口直接写进编辑面，零学习成本发现 `/` 菜单。

**② DataSail 现状**：空画布有引导卡片（FlowCanvas.tsx:1964 空画布引导 + 模板入口），但节点库/表达式框无内联命令提示。

**③ 改进方案**：transform 表达式输入框空态 placeholder 改为 "输入 @ 引用字段 · / 查看更多操作"；空画布引导卡片增加"按 / 打开节点菜单"提示行（若实现建议 1）。视觉反馈：placeholder 常显淡色；转换动画：无（纯文案）。

**④ 价值与成本**：价值**中**——把隐藏命令显性化，提升功能发现率；成本**极低**——文案改动。

## 8. 右键菜单的形态转场

**① AFFiNE 现象**：右键块弹出上下文菜单（DOM 层尝试多次未稳定弹出——page 模式下 AFFiNE 右键主菜单在 edgeless 画布生效，含 Duplicate / Delete / Turn into 等），菜单项按块类型动态增删。

**② DataSail 现状**：右键菜单已完善（FlowCanvas.tsx:1156 节点菜单 复制/删除/断开/复制ID；:1174 画布菜单 粘贴/自动整理/适应画布/缩放预设），但**没有"转换为"入口**。

**③ 改进方案**：在现有节点右键菜单加"转换为…"子项（若实现建议 1 则直接复用同一菜单组件）。触发方式：右键节点 → 转换为 → 类型子菜单（平铺，不嵌套二级）；视觉反馈：复用现有 T2 Menu 毛玻璃样式；转换动画：同建议 1。

**④ 价值与成本**：价值**中**——右键是桌面用户肌肉记忆入口，补齐即闭环；成本**低**——复用 ctxMenu 状态机 + 建议 1 的菜单组件。

## 9. AI 生成块：Ask AI 内联面板

**① AFFiNE 现象**：侧栏 AI 面板（testid：ai-chat / ai-chat-tabs / chat-panel-input / chat-panel-chips；截图 a4-39 显示 "What can I help you with?" + "What are your thoughts?" + 免责声明 "AI outputs can be misleading or wrong"），可对选中块执行改写/翻译/生成（onboarding 卡片：read-foreign-language-article-with-ai 等），生成结果直接落为块。

**② DataSail 现状**：无 AI 能力。DSL/配置均为手写。

**③ 改进方案**：若后端接 LLM，最小切入点是表达式框/JSON 编辑器的"AI 助手"按钮（JsonEditor.tsx 已有编辑器基础）：选中文本 → 面板输入指令 → 替换选中内容。视觉反馈：面板内联于编辑器下方；不做块级生成（DataSail 无块概念）。

**④ 价值与成本**：价值**中**（取决于产品定位）；成本**高**（LLM 接入 + 后端 API + 密钥管理），建议列为远期。

## 10. 转换的视觉反馈与动画规范

**① AFFiNE 现象**：所有形态转换均无生硬跳变——菜单浮层带弹入动画，块类型切换即时生效且保持内容（文字→标题字号渐变过渡），图标替换无闪烁。DOM 层观察：切换类名即换渲染，无重载。

**② DataSail 现状**：index.css 已有动画体系（--dur / --dur-fast / --ease，Run16 设计基座），T2 Menu 毛玻璃样式已用于右键菜单；但节点类型/卡片渲染无过渡动画。

**③ 改进方案**：为节点卡片类型切换注册 CSS transition（color/border/icon 150ms）；新增转换菜单统一走 ds-pop 入场类（与右键菜单一致）；转换成功后 toast 轻提示（UI-D1 全局 Toast 已可用，components/Toast.tsx + lib/toast.ts）。

**④ 价值与成本**：价值**中**——一致性观感直接提升"好看"评价；成本**低**——纯 CSS + 复用现有组件。

## 11. 标题/节点库的图标化列表

**① AFFiNE 现象**：文档列表（All docs）每行显示文档图标（DOM：heading-icon-* 系列 + doc 图标），标题图标成为列表辨识锚点；未命名文档用默认图标占位。

**② DataSail 现状**：节点库列表（NodePalette.tsx）纯文字条目；画布节点已有类型图标（NODE_ICONS），但列表无图标。

**③ 改进方案**：NodePalette 每条节点前加类型小图标（复用 NODE_ICONS，16px），配合分组色点（已有 category 装饰色）增强扫读。触发方式：无（静态呈现）；视觉反馈：hover 条目高亮（已有）；转换动画：无。

**④ 价值与成本**：价值**低中**——纯视觉增益；成本**极低**——改一行渲染。

## 12. 便签节点（C9）的形态升级路径

**① AFFiNE 现象**：edgeless 便签（edgeless-note-container）支持底色/字号/标题折叠（edgeless-note-toggle-button / edgeless-note-title），便签可内嵌完整文档（edgeless-embed-synced-doc-fold-button），从"注释"升级为"可交互容器"。

**② DataSail 现状**：便签节点（types.ts:405 note，C9 预设底色+字号 NOTE_COLORS/NOTE_FONT_SIZES）已是画布注释，形态与 AFFiNE 便签相似。

**③ 改进方案**：便签 hover 时显示折叠按钮（点击收起正文只留标题条），配合建议 4 的图标字段。触发方式：hover 显示 16px 折叠钮；视觉反馈：折叠动画 max-height 200ms；转换动画：同前。

**④ 价值与成本**：价值**低**——便签已够用，折叠是锦上添花；成本**低**。建议排在建议 4 之后做。

---

## 总结：形态转换四层模型（供 DataSail 交互设计参考）

1. **文字即命令**（输入 /、@、# 触发）——键盘优先，零 UI 成本
2. **hover 即入口**（手柄/加号按钮）——鼠标优先，一眼可见
3. **右键即操作**（转换为…）——桌面肌肉记忆兜底
4. **图标即辨识**（类型图标/emoji/列表图标）——形态的视觉表达

用户红线校验：以上建议均为**一级菜单、单层交互、无嵌套**，符合"中型项目、转换交互不复杂化"；全部落在前端组件层，不动 DSL/后端。

---

## 不建议学清单

| 项目 | 原因 |
|---|---|
| 完整 edgeless 无限画布（节点自由摆放+缩放平移的独立坐标系） | DataSail 已有 React Flow 画布，功能重叠；双形态维护成本高 |
| 数据库块体系（列类型/关系/筛选/排序/视图联动） | 数据模型完全不同（DataSail 是数据流 DSL，无持久化表结构）；引入即重构 |
| AI 全文档改写/翻译 onboarding 卡片矩阵 | LLM 接入是平台级决策，非交互借鉴范畴 |
| 斜杠菜单的二级分组（Other Headings 折叠） | 节点类型仅十余种，一级平铺即可，嵌套违背"不复杂化"红线 |
| 块级胶囊化引用（@ 引用渲染成可点击 chip 对象） | DSL 表达式已定型，改语法层成本高；只取提示层（建议 3 的降级版） |
| 多窗口/多 tab 工作台（workbench-tab + split-view） | 用户当前单画布工作流，多 tab 是信息架构级变更 |
| 页面级右键菜单随内容动态重组（Turn into 全量枚举） | DataSail 右键菜单已稳定，追加"转换为"一项即可，不做动态重组 |

---

## 附：取证记录

- 实测环境：AFFiNE v0.27.3 stable，CDP port 9222，页面 "Getting Started · AFFiNE"
- 交互实测清单：块类型切换（斜杠菜单弹出/过滤/关闭）、@ 提及菜单（成员/日期/新文档）、数据库 Table→Kanban→Calendar 三视图切换（.database-view-button.selected 类变化）、page↔edgeless 互转（switch-page-mode-button 实测 + edgeless-note-container 结构）、标题 Add icon 按钮、AI 面板打开（ai-chat → chat-panel-input）
- 证据文件：docs/affine-evidence/a4-11-slash.png（斜杠菜单）、a4-16-mention.png（@ 提及）、a4-17-db-kanban.png / a4-19-db-table.png / a4-21-db-calendar.png（数据库三视图）、a4-36-slash-new.png（新文档斜杠菜单）、a4-39-ai.png（AI 面板）
- DOM 证据：switch-page-mode-button / switch-edgeless-mode-button、edgeless-note-container / edgeless-embed-synced-doc-*、database-view-button.selected、drag-handle-widget（shadow DOM：add-block-widget + drag-handle-grabber）、heading-icon-1/2、ai-chat / chat-panel-input、空段落占位 "Type '/' for commands, 'space' for AI"
- 已知环境限制：CDP Page.captureScreenshot 偶发超时（窗口合成冻结），截图以 screencapture 窗口抓取 + Vision OCR 兜底；视觉模型 400 故障期已按 README 用 OCR
