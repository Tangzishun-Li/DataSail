# AFFiNE edgeless 无限画布借鉴分析报告（画布维度 A1）

> 调研对象：AFFiNE v0.27.3（Electron，macOS arm64），CDP 实机驱动取证（2026-08-10）
> 对照对象：DataSail 前端画布 `frontend/src/components/FlowCanvas.tsx`（@xyflow/react 12.11）+ FlowNodeCard
> 证据形式：CDP DOM 选择器 / OCR 文本 / 截图（`docs/screenshots/affine-a1/`）
> 红线：中型项目、不做花里胡哨、考虑屏幕占比

---

## 一、建议补齐（真实差距，按价值排序）

### 1. 首次进入画布的操作提示浮层（低成本高收益）

- **① AFFiNE 现象**：首次进入 edgeless 画布，中央偏上出现半透明提示条 "Canvas Operation"：`hold space for panning / or middle mouse button also works / cmd+scroll or ctrl+scroll for zooming`（OCR 取证，见 `edgeless-canvas-operation-hint.png`）。新用户 3 秒内学会平移/缩放两个核心手势，不占常驻空间（悬停显示）。
- **② DataSail 现状**：无任何首次引导；快捷键只藏在 Ctrl+/ 面板（FlowCanvas.tsx:1784-1825 的 ShortcutTable）。新用户首次打开长流程时不知道「滚轮缩放 / 中键平移 / Ctrl+滚轮缩放」，只能自己试。
- **③ 改进方案**：FlowCanvas 挂载时若 `localStorage` 无 `ds_canvas_hint_seen`，在画布右下角（缩放控件上方）显示一条 6-8 秒自动消失的提示气泡：「滚轮缩放 · 中/右键拖动平移 · Ctrl+滚轮缩放 · 双击节点聚焦」+「不再提示」勾选。落点：FlowCanvas.tsx 新增 `FirstRunHint` 小组件（可放 FlowCanvasOverlays.tsx），状态存 localStorage。
- **④ 价值与成本**：价值 高（新用户上手成本直降，纯前端无后端改动）；成本 低（~40 行，无依赖）。

### 2. 空格键平移（Space+drag，触控板用户的第二平移通道）

- **① AFFiNE 现象**：提示明确写 "hold space for panning"，空格按住 + 左键拖动 = 平移（CDP 拖拽验证：左键在空白处拖动不产生位移/框选，空格+拖才平移）。空间键临时切手型是白板/画布类工具的事实标准（Figma/Miro/Excalidraw 同款）。
- **② DataSail 现状**：`panOnDrag={[1, 2]}`（中键/右键拖动平移，FlowCanvas.tsx:1691）+ `panOnScroll`（双指滚动平移）。macOS 触控板用户中键不存在、右键需按住 Control 才能触发，实际平移路径只有双指滚动一种。
- **③ 改进方案**：给 `<ReactFlow>` 加 `panActivationKeyCode="Space"`（React Flow 原生支持），空格+左键拖拽即平移；并在快捷键面板（FlowCanvas.tsx:1788-1795）补一行 `['Space + 左键拖拽', '临时平移画布']`。与现有 selectionOnDrag 不冲突（React Flow 内部已处理按键优先级）。
- **④ 价值与成本**：价值 中高（mac 触控板用户最直接的收益）；成本 低（1 个属性 + 1 行文档）。

### 3. 便签节点折叠（点击标题条收起为色条）

- **① AFFiNE 现象**：edgeless 便签头部有 `edgeless-note-toggle-button`（折叠按钮），点击后 `edgeless-note-clip-container` 高度归零（实测 DOM 高度 1411→0），整卡收成标题条；再点展开（0→238 恢复）。折叠后画布上只剩标题，适合画布信息密度管理。
- **② DataSail 现状**：C9 便签节点（FlowNodeCard.tsx:194-228）固定卡片形态（w-44），无折叠交互；想隐藏内容只能删除节点。分组有折叠（FlowCanvas.tsx:1835-1876）但便签没有。
- **③ 改进方案**：C9 便签节点标题条右侧加折叠按钮（复用分组折叠的 chevron 交互，FlowCanvas.tsx:1874-1878 同款）；折叠态渲染为仅标题条的窄卡（高度 ~36px，config 里加 `collapsed: boolean`，DSL 序列化与撤销栈走现有 node data 通道）。属性面板同步暴露折叠开关。
- **④ 价值与成本**：价值 中（画布信息密度管理，便签多的流程直接受益）；成本 低（FlowNodeCard.tsx 单组件改造 + dsl.ts 类型扩展）。

### 4. 选中便签的头部操作条（折叠 / 在页面查看 / 信息 / 复制链接 → 适配为 折叠 / 复制 / 删除 / 改色）

- **① AFFiNE 现象**：选中便签后头部浮出 4 个图标按钮：`edgeless-note-toggle-button`（折叠）、`edgeless-note-view-in-page-button`（在页面中查看）、`edgeless-note-info-button`（信息）、`edgeless-note-link-button`（复制链接）—— 元素级操作就近呈现，不占常驻工具栏（CDP DOM 取证，见 `edgeless-note-selected.png`）。
- **② DataSail 现状**：便签操作全部走节点右键菜单（C8，FlowCanvas.tsx:1156-1190）与属性面板；无「选中即浮出操作条」。右键菜单路径长（右键→找菜单项→点击），高频操作（复制/删除）反而慢。
- **③ 改进方案**：C9 便签选中时（`selected.kind==='node'`）在卡片右上角浮出 3 个小型图标按钮：复制 / 改色（循环 NOTE_COLORS）/ 删除；复用现有 handler（`copySelection` / `deleteSelected`，FlowCanvas.tsx 已有），仅新增渲染层。普通节点可暂不跟进（便签是注释场景，操作频率最高）。
- **④ 价值与成本**：价值 中（便签高频编辑场景提速明显）；成本 中（FlowNodeCard 新增 hover 浮层 + 事件透传，~80 行）。

### 5. 缩放控件自动收起 / 悬浮展开（省屏幕占比）

- **① AFFiNE 现象**：缩放条默认收起为左下角一个小圆钮 `AFFINE-EDGELESS-ZOOM-TOOLBAR-WIDGET`（36×36，悬停 tooltip "Toggle Zoom Tool Bar"，OCR 取证 `edgeless-zoom-toggle.png`）；点击/悬停才展开完整缩放条（缩放百分比 65%/100% 实测可见）。常驻仅占 36px，画布利用率高。
- **② DataSail 现状**：自定义缩放控件（CustomControls，FlowCanvasOverlays.tsx:10-56）常驻左下角，含 放大/缩小/百分比/50%/100%/适应画布 6 个按钮，横向占用约 180px+。画布空间被永久占用。
- **③ 改进方案**：给 `.ds-zoom-controls` 加「自动收起」开关（默认开）：鼠标离开控件 2s 后收成单个百分比圆钮，悬停展开（纯 CSS + onMouseEnter/Leave，动画 180ms 复用现有 ds-pop）。设置页 S1「画布默认缩放档」旁加「缩放控件自动收起」开关持久化到 prefs。
- **④ 价值与成本**：价值 中（屏幕占比红线直接相关，画布工具类产品标配）；成本 低（FlowCanvas.tsx + FlowCanvasOverlays.tsx 状态与 CSS，~60 行）。

### 6. 便签宽度自适应 + 随缩放等比缩放（对标 498px 宽便签）

- **① AFFiNE 现象**：edgeless 便签（`edgeless-note-container`）宽 498px 固定（DOM 实测 498×286 / 498×1398 等），内容区 `edgeless-note-clip-container` 随文字量自动增高；缩放时整个便签（含文字）等比缩放 —— 画布上的便签始终是「纸片」观感，而非页面。
- **② DataSail 现状**：C9 便签固定 `w-44`（176px），长文本在窄卡里折行成很高的卡片；且 React Flow 节点缩放时文字不缩放（节点尺寸固定），便签在高倍缩放后文字小到不可读。
- **③ 改进方案**：便签宽度放开为 176→256px 可配置（config.width，默认 224），标题条右侧加宽窄调节（类似分组，FlowCanvas.tsx 分组标题条同款交互）；文字按 `font_size` 预设（NOTE_FONT_SIZES 已有）在低倍缩放下自动升一档字号（viewport.zoom<0.7 时用 lg）。落点 FlowNodeCard.tsx note 分支。
- **④ 价值与成本**：价值 中（便签是注释场景主力，可读性直接决定使用意愿）；成本 中（宽度配置 + 缩放联动逻辑，~70 行）。

### 7. 节点库工具分组 + 「更多」收纳（对标工具栏分页）

- **① AFFiNE 现象**：底部工具栏分「快捷工具」（Select/Frame/Connector/Link）+「高级工具」（Note/Pen/Eraser/Shape）两组，右侧箭头翻页到第二页（Mind Map / Template）——`EDGELESS-TOOLBAR-WIDGET` shadow DOM 实测：`edgeless-default-tool-button` / `edgeless-frame-tool-button` / `edgeless-connector-tool-button` / `edgeless-link-tool-button` / `edgeless-note-senior-button` / `edgeless-pen-tool-button` / `edgeless-eraser-tool-button` / `edgeless-shape-tool-button` / `edgeless-mindmap-tool-button` / `edgeless-template-button`。高频工具永远 1 次点击可达。
- **② DataSail 现状**：节点库（NodePalette）平铺所有节点类型，无分组/分页/「常用」区；节点类型增多后（当前 12+ 类）找节点靠滚动 + 搜索（F2 已做节点搜索，FlowCanvas.tsx:1744-1758）。
- **③ 改进方案**：NodePalette 顶部加「常用」一行（最近添加的 4 类节点，localStorage 记频次）+ 分隔线；剩余按 NODE_META 分类折叠。不做分页（与 F2 搜索互补即可）。
- **④ 价值与成本**：价值 中低（搜索已覆盖低频场景，常用区省 1-2 秒高频操作）；成本 低（NodePalette 单组件，~50 行）。

### 8. 画布背景样式可配置（网格/点阵/关闭，设置页）

- **① AFFiNE 现象**：画布背景为纯点阵：`radial-gradient(rgb(230,230,230) 1px, rgb(255,255,255) 1px)`，`background-size: 13px 13px`（CDP computed style 实测，class `edgeless-background`）。单一 13px 点阵非常克制，白底灰点，不干扰内容。
- **② DataSail 现状**：双层背景——64px 细网格线 + 16px 圆点（FlowCanvas.tsx:1695-1696，`rgba(255,255,255,0.035)` + `#2e2e35`）。深色主题下视觉偏密（线+点叠加），且不可配置。
- **③ 改进方案**：背景收敛为「点阵 / 网格 / 无」三档，默认点阵（保留现有双层作为「网格」档）；设置页 S1 加「画布背景」下拉，prefs 持久化，FlowCanvas 按 pref 渲染 Background 组合（React Flow 原生支持多个 Background，切换只需换 variant/gap）。
- **④ 价值与成本**：价值 中低（主观审美项，但设置页已有 S1 先例，顺手）；成本 低（prefs + 条件渲染，~40 行）。

---

## 二、已对齐 / DataSail 领先项（确认，无需动）

### 9. 缩放百分比显示与预设档 —— 已对齐
- **① AFFiNE**：缩放条显示当前百分比（实测 65%/100%），可展开调节。
- **② DataSail**：CustomControls 常显百分比 + 50%/100%/适应画布预设（FlowCanvasOverlays.tsx:25-56，C1 已完成）。
- **③ 方案**：保持现状；如做第 5 条（自动收起），百分比随收起圆钮保留显示。
- **④ 价值与成本**：无需改动。

### 10. 双击交互（节点 1:1 聚焦 / 空白适应画布）—— 已对齐
- **① AFFiNE**：edgeless 双击空白创建元素，无节点聚焦概念（画布元素即内容）。
- **② DataSail**：P0-3 已实现双击节点 → 1:1 居中聚焦、双击空白 → 适应画布（FlowCanvas.tsx:764+、zoomOnDoubleClick={false}）。对数据流平台（节点是主体）比 AFFiNE 的交互更贴场景。
- **③ 方案**：保持现状。
- **④ 价值与成本**：无需改动。

### 11. 小地图 —— DataSail 领先（AFFiNE 无）
- **① AFFiNE**：全 DOM+shadow root 检索无任何 minimap 组件（CDP 实测 `minimap` 命中 0）。长画布导航靠缩放条 + 平移。
- **② DataSail**：a1polish 小地图已落地（FlowCanvas.tsx:1707-1723，MiniMap 可按类型着色、点击跳转、pannable/zoomable），长流程导航能力优于 AFFiNE。
- **③ 方案**：保留并作为卖点；后续可在小地图加「当前视口矩形」更明显的高亮（maskColor 已有，微调即可）。
- **④ 价值与成本**：保持现状（可选微调，成本低）。

### 12. 框选多选与选中态 —— 已对齐
- **① AFFiNE**：选中元素出现 `block-active` 类高亮（CDP 实测 note 选中后 class 含 `block-active`），画布元素选中态由 surface 绘制。
- **② DataSail**：UI-T6 框选虚线框 + 淡蓝填充 + `ds-node-select` 蓝色描边光晕（FlowCanvas.tsx:42-46、FlowNodeCard.tsx:200-213），左键拖拽框选（selectionOnDrag，:1690）——视觉反馈比 AFFiNE 更明确。
- **③ 方案**：保持现状。
- **④ 价值与成本**：无需改动。

---

## 三、不建议学（中型项目红线清单）

1. **自由形状工具 / 手绘笔 / 激光笔 / 思维导图工具**（`edgeless-shape-tool-button` / `edgeless-pen-tool-button` / `edgeless-eraser-tool-button` / `edgeless-mindmap-tool-button`）：数据流平台的「节点」本身就是图形，自由绘图与思维导图与节点画布语义重叠，纯属功能堆叠；激光笔/手绘是演示场景需求，DataSail 无此场景。成本高、价值低。
2. **页面 ↔ 画布双模式**（switch-page-mode-button / switch-edgeless-mode-button 双态切换）：AFFiNE 是文档产品，页面与画布是一体两面；DataSail 是纯流程画布，引入「页面模式」等于重做一套文档编辑器，超出中型项目边界。
3. **嵌入同步文档（edgeless-embed-synced-doc-*）**：把另一个文档实时嵌入画布（实测 "How to use folder and Tags" 370×607 卡片 + fold/title/info/copy-link 头部）。DataSail 无文档体系，流程之间也没有「嵌入」需求（已有引用/共享链接），此功能无从映射。
4. **Frame 演示模式**（sidebar-tab-frame + AFFINE-FRAME-TITLE-WIDGET）：框选内容成「帧」再走幻灯片演示，是笔记软件做汇报的场景。DataSail 已有分组（C5，FlowCanvas.tsx:1831-1900）承担视觉组织职责；演示需求可用「截图导出 + 外部演示工具」覆盖，不做演示运行时。
5. **工具栏分页翻页**（senior-nav prev/next 翻到 Mind Map/Template）：工具超过一屏才需要分页；DataSail 节点库已用 F2 搜索 + 常用区（建议 7）覆盖，分页动画/翻页状态纯装饰。
6. **画布内嵌视频/网页等富媒体块**：DataSail 数据流画布没有内容消费场景，嵌入媒体只增加渲染复杂度和安全面。
7. **无限画布的「缩放越界缓动」「弹性回弹」等物理手感细节**：AFFiNE 在缩放动画上做了大量阻尼调教，但 DataSail 是工具型画布（节点操作 > 浏览），当前 180ms cubic-bezier 过渡（FlowCanvas.tsx:49）已够用，过度打磨手感收益递减。

---

## 附：证据索引

| 证据 | 位置 |
|---|---|
| 首次操作提示 OCR | `docs/screenshots/affine-a1/edgeless-canvas-operation-hint.png`（"hold space for panning / middle mouse button also works / cmd+scroll or ctrl+scroll for zooming"） |
| 工具栏 DOM | `EDGELESS-TOOLBAR-WIDGET` shadow root：default/frame/connector/link/note/pen/eraser/shape/mindmap/template 十个 tool-button |
| 缩放收起钮 + tooltip | `AFFINE-EDGELESS-ZOOM-TOOLBAR-WIDGET` @(261,736) 36×36，tooltip "Toggle Zoom Tool Bar"（OCR 于 `edgeless-zoom-toggle.png`）；缩放百分比 65%/100% 实测 |
| 点阵背景 | `.edgeless-background` computed style：`radial-gradient(rgb(230,230,230) 1px, rgb(255,255,255) 1px)` 13px repeat |
| 便签折叠 | `edgeless-note-toggle-button` 点击后 `edgeless-note-clip-container` 高度 1411→0→238 |
| 便签头部四钮 | `edgeless-note-toggle-button` / `edgeless-note-view-in-page-button` / `edgeless-note-info-button` / `edgeless-note-link-button`（截图 `edgeless-note-selected.png`） |
| 嵌入同步文档 | `edgeless-embed-synced-doc-fold-button/title/info-button/copy-link-button`，容器 370×607 |
| Frame 组件 | `AFFINE-FRAME-TITLE-WIDGET` ×2（含 bg-color 样式），`sidebar-tab-frame` 侧栏入口 |
| 画布表面 | `AFFINE-SURFACE` + CANVAS 743×699（形状/连线 canvas 绘制，便签 DOM 覆盖层） |
| DataSail 对照 | FlowCanvas.tsx:1650-1723（ReactFlow 配置/Background/MiniMap/CustomControls）、:458-498（P0-3 视口）、:1156-1190（C8 右键）、:1831-1900（C5 分组）、FlowCanvasOverlays.tsx:10-56（缩放控件）、FlowNodeCard.tsx:194-228（C9 便签）、docs/轨迹日志.md:90（C6-C9 画板批） |
