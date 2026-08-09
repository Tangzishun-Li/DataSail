# AFFiNE 操作逻辑分析：快捷键与操作流借鉴报告（A3）

> 分析对象：AFFiNE v0.27.3（macOS Electron，CDP 裸协议驱动，端口 9222）
> 分析人：uic1（AFFiNE-A3 子卡）｜日期：2026-08-10
> 方法：CDP eval/click/key 实际操作 + DOM 取证（testid / innerText / 事件序列）；窗口被用户关闭期间截图通道不可用，证据以 DOM 为主、截图为辅。
> 对照对象：DataSail 流程列表（FlowsPage.tsx）/ 编辑器（FlowEditorPage.tsx）/ 画布（FlowCanvas.tsx）

## 总览

用户对 AFFiNE 的印象是「所有东西都蛮顺手的」。本次实测验证了 12 个操作流，AFFiNE 的顺手主要来自三个设计取向：

1. **零确认**：新建即打开、编辑即保存（Syncing 状态条）、hover 即出手柄——不打断心流；
2. **一入口多命令**：⌘K 面板把「搜索 + 导航 + 设置」收进一个输入框，背一个快捷键覆盖 90% 跳转；
3. **列表即预览**：All docs 每行带首段摘要 + 双时间戳（创建/更新），扫一眼就知道内容与新旧。

DataSail 已有 ⌘K 节点搜索（F2，Ctrl+F）、自动保存（F3）、右键菜单（C8）、参数预设（C7）、版本历史（C4）、星标（F9）、通知（F7）、工作台（F8）。本报告聚焦「操作逻辑」维度：AFFiNE 哪些流比我们顺、为什么顺、怎么低成本平移。

---

## 建议 1：⌘K 升级为全局命令面板（搜索 + 导航 + 设置一体）

**① AFFiNE 现象（DOM 证据）**：`Meta+k` 打开 `cmdk-quick-search` 面板（placeholder「Search docs or paste link...」），焦点自动落入输入框。面板分四段：Recent（最近文档 + 精确时间戳，如 "Getting Started k · Aug 10, 2026, 4:05:54 AM"）、Navigation（Go to all docs / Go to Collection List / Go to Tag List / Go to workspace / Go to Settings / Go to trash）、设置项（切换明暗主题、字体、语言）、命令。输入即过滤，`Escape` 关闭。实测：Meta+k → 面板出现 → 输入「Getting」→ 结果即时过滤 → Escape 关闭，全程无鼠标。

**② DataSail 现状**：F2 只做了画布节点搜索（FlowCanvas.tsx:358 Ctrl+F，`nodeSearchActive` 标志让位其他快捷键）；快捷键面板是只读的 Ctrl+/ 说明表（FlowCanvas.tsx:1761），不能执行命令。⌘K 键位未占用。

**③ 改进方案**：把 F2 的 Ctrl+F 扩展为双键位（保留 Ctrl+F 兼容，新增 ⌘/Ctrl+K 全局入口），面板从「节点搜索」升级为三类结果：① 节点（现有 F2 逻辑）② 流程跳转（去流程列表 / 去设置 / 去试运行面板 / 去版本历史）③ 命令（新建流程、自动整理、适应画布、切换明暗主题）。输入框 focus 自动落入；Escape 关闭；面板打开期间沿用现有 `nodeSearchActive` 让位机制。

**④ 价值与成本**：价值高——一个键覆盖「找东西 + 跳页面 + 执行命令」三类高频动作，减少鼠标扫视与点击；成本中——F2 已有搜索 UI 骨架，主要工作在命令注册表与路由映射。

---

## 建议 2：列表行 hover 即出操作按钮（取代「先选中再右键」）

**① AFFiNE 现象（DOM 证据）**：All docs 列表每行 `doc-list-item` 上 hover，行尾出现三个图标按钮（复制/更多），无需右键、无需点击选中。实测 hover 后行内按钮 `offsetWidth > 0` 出现，点「⋯」即弹菜单（打开/重命名/移动/删除）。侧边栏树节点同理：hover 出 `navigation-panel-tree-node-ope`（…）按钮。

**② DataSail 现状**：FlowsPage.tsx:622-640 列表行已用 `group-hover:opacity-100` 做 hover 淡入（这是对的！），但操作入口是单个 ⋮ Menu，且卡片式布局行高较大；编辑器内节点操作依赖右键菜单（FlowCanvas.tsx C8）或选中后键盘。

**③ 改进方案**：维持现有 hover 淡入，但把 ⋮ 单入口拆为「⋮ + 复制」两个独立按钮（AFFiNE 模式），复制是最常用操作，值得一个显式图标位；画布节点同理：hover 节点右上角浮出「复制 / 删除」小按钮（不抢右键菜单，只是快捷通道）。

**④ 价值与成本**：价值中高——复制/重命名是列表页第二高频操作，显式按钮比 Menu 少一次点击；成本低——FlowsPage 已有 hover 框架，加两个 button 即可。

---

## 建议 3：列表行摘要预览 + 双时间戳（创建/更新）

**① AFFiNE 现象（DOM 证据）**：All docs 每行 `doc-list-item` = 标题 + 首段文字预览（如 "Welcome to AFFiNE! You can start with a normal page..."）+ 两个相对时间（"2m ago | 1m ago"，创建/更新并列）。扫列表即可判断「这是什么文档、新旧程度」，不用点进去。

**② DataSail 现状**：FlowsPage.tsx:648 只显示「#id · 更新于 {formatTime(updated_at)}」一个绝对/相对时间（`formatTime` 已实现 刚刚/分钟前/小时前，FlowsPage.tsx:50-58）；无创建时间、无内容预览。卡片有 description 字段但常为空。

**③ 改进方案**：行尾改为「创建 x 分钟前 · 更新 y 分钟前」双时间（后端已存 created_at/updated_at，纯前端展示改动）；摘要位取 description，为空时取 DSL 首个节点的 label 或「N 个节点」自动摘要（frontend 已有 nodes 数据，`nodes.length` 一行代码）。

**④ 价值与成本**：价值中——双时间帮用户判断「哪个流程是最近在弄的」，摘要减少无效点开；成本低——纯展示层改动，无后端变更。

---

## 建议 4：新建流程「即建即开」+ 空状态引导（Start/With AI/Template 提示）

**① AFFiNE 现象（DOM 证据）**：侧边栏 `sidebar-new-page-button`（+ 按钮）点击 → 立即新建 "Untitled" 文档并打开（实测：点击后 workbench-tab 变为 "Untitled"，标题 `title-edit-button` 显示 Untitled），**无弹窗、无确认**。空文档正文显示引导：「Start / With AI / Template / Edgeless / Bi-Directional Links / Show」+ 文档内 "Click anywhere to start typing"。

**② DataSail 现状**：FlowsPage.tsx:163 F8 工作台「新建流程」→ `/flows?new=1` 自动打开新建弹窗（有确认步骤）；空画布有模板引导浮层（FlowEditorPage.tsx:1925 C3 场景模板库 + 空画布引导），但新建流程本身走弹窗。

**③ 改进方案**：保留弹窗（名称是 DataSail 必填语义，弹窗合理），但把弹窗默认焦点放在名称输入框并支持回车即建（核对现有弹窗是否已如此）；空画布引导文案对齐 AFFiNE 的「点击任意处开始」——DataSail 空画布已有引导浮层，补一句「点击画布任意处开始拖入节点」即可，成本极低。

**④ 价值与成本**：价值中低——DataSail 弹窗路径已不繁琐，主要是文案/焦点微调；成本低。

---

## 建议 5：删除走「软删除 + 回收站恢复」（对照 AFFiNE Trash）

**① AFFiNE 现象（DOM 证据）**：侧边栏 `trash-page`（Trash）入口 → 回收站页显示 "Deleted docs will appear here."（空态文案）；删除的文档进 Trash 而非消失，可从回收站恢复（README 父卡素材确认 Trash 是恢复入口）。

**② DataSail 现状**：FlowsPage.tsx 有「归档/取消归档」（软标记，列表 filter archived 可恢复——这条已接近回收站）；但「删除…」是**硬删除**：backend/app/routers/flows.py:117 `delete_flow` 直接 `db.delete(flow) + commit`，删了即永久丢失，无法恢复。

**③ 改进方案**：把「删除」改为软删除（加 `deleted_at` 字段，列表默认过滤，新增「回收站」视图按 deleted_at 倒序 + 恢复/彻底删除按钮），复用现有 archived 的 UI 模式（FlowsPage 已有 archived filter 的完整实现可复制）。后端改动集中在 flows.py 的 delete/patch 两个函数。

**④ 价值与成本**：价值高——硬删除是数据安全事故高发点，误删一个跑了 N 天的流程无法找回；成本中——后端加字段 + 列表加 filter，前端复用 archived 模式，工作量约 1 个中卡。

---

## 建议 6：试运行面板与画布可并排（Split View 的轻量版）

**① AFFiNE 现象（DOM 证据）**：tab 栏 `split-view-label` 按钮点击 → 出现 `split-view-panel` 分割面板（实测点击后 DOM 中 split-view-panel 出现，标题区一份、编辑器一份并排），同一文档双视图（page + edgeless）可同时看。

**② DataSail 现状**：FlowEditorPage 的试运行面板与画布是「整页切换」（RunDetailDrawer 是抽屉/弹层，画布在下层），无法同时看「改画布 + 看运行结果」；版本历史是 Modal（VersionHistoryModal）。

**③ 改进方案**：轻量版——试运行面板从抽屉改为「右侧可折叠分栏」（画布左、结果右，拖分隔条调宽），或至少支持「固定分栏模式」开关。不做 AFFiNE 的完整多视图 tab 体系（成本过高，见不建议学清单）。

**④ 价值与成本**：价值中——改画布看结果来回切换是试运行高频摩擦；成本中——FlowEditorPage 布局改造 + 画布宽度自适应（React Flow 对容器 resize 已有 fitView 支持）。

---

## 建议 7：hover 块级手柄（画布节点的轻量快捷条）

**① AFFiNE 现象（DOM 证据）**：page 编辑器内 hover 段落 → 左侧出现两个 20x20 按钮（实测：`trarl2e` 类按钮在段落左侧 x=190/+ 图标 与 x=214/⋯ 图标，随 hover 出现），一个「+」插入新块、一个「⋯」块操作菜单；块本体 `data-drop-target-for-element=true` 支持拖拽重排。块级操作不需要先选中块。

**② DataSail 现状**：画布节点操作 = 选中（点击/框选）→ 右键菜单（FlowCanvas.tsx C8）或 Ctrl+C/V/D 键盘；无 hover 即出的快捷条。节点左上角有删除按钮（React Flow 默认）但功能单一。

**③ 改进方案**：给 FlowNodeCard 加 hover 快捷条（右上角浮出 2-3 个 24px 图标按钮：复制、断开连线、删除），与现有右键菜单共用同一套 handler（FlowCanvas 已有 copyNodes/deleteSelection 函数可复用）；删除按钮 hover 出现、红色警示。注意与 React Flow 的 selected 态视觉区分。

**④ 价值与成本**：价值中——把「选中→右键→选操作」降为「hover→点图标」，节点高频操作（复制/删除）提速明显；成本中——FlowNodeCard 加浮层 + 事件透传，注意与拖拽手柄（nodesDraggable）不冲突。

---

## 建议 8：版本历史支持「预览即回滚」双栏对比（对照 AFFiNE 无感版本流）

**① AFFiNE 现象（DOM/行为证据）**：AFFiNE 文档无「保存」按钮，所有编辑实时落库（顶部状态条 Syncing/Saved），历史版本通过右上角 Info 面板查看；用户心智是「不用管保存，随时可回溯」——撤销栈（Meta+Z 实测生效）与自动保存共存，撤销不影响已保存内容。

**② DataSail 现状**：F3 自动保存已有（FlowEditorPage.tsx:387-441，dirty 后 9s 防抖落库，失败重试）——机制上已对齐；标题栏「未保存/已保存 时间」徽标（FlowEditorPage.tsx:1091-1107）提供状态反馈；C4 版本历史（VersionHistoryModal）已支持对比 diff + 一键回滚。

**③ 改进方案**：DataSail 在自动保存上已不输 AFFiNE，唯一差距是**保存时机反馈**：AFFiNE 的 "Syncing..." 是「正在保存」的即时态，DataSail 的「未保存」是「还没保存」的警示态。建议在自动保存触发瞬间闪一下「保存中…」toast 或标题栏短暂显示「保存中」→「已保存」，让用户感知 9s 防抖不是「没保存」。成本极低（autoSave 函数内 flash 一下）。

**④ 价值与成本**：价值低中——行为已对齐，只差感知层；成本低（约 5 行）。

---

## 建议 9：标签（Tags）作为星标的补充整理维度

**① AFFiNE 现象（DOM 证据）**：侧边栏 `navigation-panel-tags`（Tags）+ `navigation-panel-bar-add-tag-button`（+ 按钮）→ 点击后**内联**出现输入框（实测：输入「测试标签」回车，Tags 列表即时出现该标签，无需弹窗）；文档可打多标签，⌘K 面板可 "Go to Tag List"。标签是 AFFiNE 的第二整理维度（第一是 Favorites）。

**② DataSail 现状**：只有 F9 星标（布尔二值）和归档；无标签体系。星标是「收藏/置顶」，无法表达「数据源类/报表类/待上线」等多分类语义。

**③ 改进方案**：给 Flow 表加 tags 字段（JSON 数组或关联表），列表页标题旁加标签 chip + 内联创建（复用 AFFiNE 的「+ 即输入即回车即创建」交互）；列表 filter 加「按标签筛选」。若不想动后端，先做前端 localStorage 标签（成本更低但不可跨设备）。

**④ 价值与成本**：价值中——多分类整理是流程多了之后的真实需求（星标不够用）；成本中高——涉及后端 schema；可用 localStorage 方案先验证需求。

---

## 建议 10：Share 菜单的「快捷入口 + 快捷键提示」模式

**① AFFiNE 现象（DOM 证据）**：右上 `local-share-menu-button`（Share）点击 → 菜单：Export / "Sharing docs requires AFFiNE Sync" / **Copy Link（⌘+⌥+C）**。关键点：菜单项右侧直接标注快捷键（⌘+⌥+C），用户从菜单学到快捷键后下次直接按。

**② DataSail 现状**：分享是独立弹窗 ShareDialog（FlowEditorPage.tsx:2117-2119，流程编辑器内）+ FlowsPage 行内 Menu「管理分享链接…」；「复制调用地址」按钮在标题栏（FlowEditorPage.tsx:1088-1096），无快捷键；Ctrl+/ 快捷键面板（FlowCanvas.tsx:1761）列出了快捷键但不含分享相关。

**③ 改进方案**：给「复制分享链接」加快捷键（如 ⌘/Ctrl+Shift+C），在 ShareDialog 按钮旁标注快捷键字符；快捷键面板补一行。低成本高感知——用户背一个键就少一次「打开分享→复制」的往返。

**④ 价值与成本**：价值低中——分享操作频率不高但复制链接是固定动作；成本低。

---

## 建议 11：多标签页（workbench-tab）——AFFiNE 最值得抄的「大件」

**① AFFiNE 现象（DOM 证据）**：顶栏 `workbench-tab`（data-active/data-pinned 属性）+ `add-tab-view-button`（+ 新标签）+ `close-tab-button`（× 关闭）+ `app-navigation-button-back/forward`（标签内后退/前进，实测：从 Getting Started 点 back 回到 All docs，再 forward 回文档——**导航历史是标签级的**）。多开文档互不干扰，且每个标签有自己的浏览历史。

**② DataSail 现状**：单文档编辑模型——编辑器一次只能开一个流程（路由 `/flows/:id`），看另一个流程必须返回列表再进；无标签概念，浏览器前进后退是整页的（FlowEditorPage.tsx:288 未保存离开提醒处理了浏览器级前进后退）。

**③ 改进方案**：中等成本版——FlowEditorPage 顶部加「已打开流程」chip 条（点击切换，× 关闭），用 sessionStorage 维护打开列表，不引入路由级多标签；完整版（URL 级多标签）成本高，暂缓。切换时沿用现有 dirty 离开提醒逻辑。

**④ 价值与成本**：价值高——「同时改两个流程」是真实场景（对照着改、复制粘贴节点）；成本中高——chip 条方案成本中，但 dirty 状态管理要小心（每标签独立 dirty）。

---

## 建议 12：导入入口下沉到侧边栏 + 多格式扩展

**① AFFiNE 现象（DOM 证据）**：侧边栏 `slider-bar-import-button`（Import）→ 模态框 `import-modal` 列出：Markdown (.md) / Markdown with media (.zip) / HTML / Notion / Obsidian Vault / Bear / OneNote / Docx / Snapshot (.affine)——一个入口吃所有格式，且每种格式有说明文字。

**② DataSail 现状**：导入在 FlowsPage 顶部按钮（FlowsPage.tsx:378-389「导入 .flow.json 流程包」），只支持自家 .flow.json 格式；编辑器页无导入入口。

**③ 改进方案**：当前阶段**不建议扩格式**（.flow.json 是 DataSail 专有 DSL，Markdown 导入语义不对应），但可以学「入口常驻」：把导入按钮同时放到编辑器标题栏（文件类操作区，FlowEditorPage.tsx:811 已有文件操作组），让用户在任何页面都能导入，不用先回列表。成本极低。

**④ 价值与成本**：价值低——导入频率本就不高；成本低（一个按钮位）。

---

## 不建议学（清单）

1. **完整分割视图/多视图 tab 体系（split-view 全套）**：AFFiNE 是文档型应用，多视图是其核心卖点；DataSail 是单画布编辑器，引入 split-view 需要重构编辑器容器 + React Flow 多实例，成本极高，收益仅在少数对比场景。建议 6 的「结果分栏」已足够。
2. **⌘K 里的 20+ 语言切换列表**：DataSail 无国际化需求。
3. **Edgeless/Page 双模式**：AFFiNE 的 page↔edgeless 切换（switch-page-mode-button）本质是两种渲染引擎；DataSail 的画布就是主形态，无需第二模式。
4. **AI 入口（With AI / ai-chat 整套）**：DataSail 无 AI 后端，UI 先行为空壳。
5. **Journals（日历日记）**：文档型产品的日期整理流，DataSail 场景不符。
6. **@ 提及与双向链接（Bi-Directional Links）**：文档图特性，流程编辑器无对应语义。
7. **块级拖拽手柄（拖段落重排）**：AFFiNE 块是流式文档，DataSail 是自由画布（React Flow 拖拽已原生支持），无需在节点上复刻块手柄；建议 7 的快捷条才是对位方案。

---

## 证据附录

- 截图：`affine-ref/03-editor.png`（父卡）、`/tmp/a3-newdoc.png`（新建文档页，OCR 可见 Add icon/Title/Info）、`/tmp/a3-splitview.png`（分割视图面板）
- DOM 取证记录（cdp.py eval 输出）：
  - ⌘K：`cmdk-quick-search` + placeholder + Recent/Navigation/设置 三段内容
  - 新建：`sidebar-new-page-button` 点击 → Untitled 打开（workbench-tab 变化）
  - 导航：`app-navigation-button-back/forward` 实测往返 All docs ↔ 文档
  - 块手柄：hover 后 `trarl2e` 按钮（+ / ⋮）出现于段落左侧
  - 多选：Select all → "6/6" / "Clear selection" / "6 doc(s) selected"
  - 导入：`import-modal` 9 种格式列表
  - 模板：`sidebar-template-doc-entrance` → "No template / Create new template"
  - 回收站：`trash-page` → "Deleted docs will appear here."
  - 分享：`local-share-menu` → Export / Enable AFFiNE Sync / Copy Link ⌘+⌥+C
  - 标签：`navigation-panel-bar-add-tag-button` 内联创建「测试标签」成功
  - 多标签：`workbench-tab` / `add-tab-view-button` / `close-tab-button`
  - 分割视图：`split-view-label` → `split-view-panel`
