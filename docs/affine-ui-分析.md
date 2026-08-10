# AFFiNE UI 界面分析：视觉与信息架构借鉴报告

> 任务：t_3db258b9（AFFiNE-A2）｜2026-08-10
> 方法：CDP 实际驱动 AFFiNE v0.27.3（Electron）+ 截图 OCR + DOM computed style 取证，逐条对照 DataSail 现状
> 证据目录：本文件同目录 `affine-ui-证据/`（01~05 截图为 CDP 实拍），正文中的样式数值均为实测 computed style
> 结论速览：AFFiNE 值得学的是「信息架构分组 + 主题切换 + 命令面板 + 克制动效」，不值得学的是「AI 全家桶 + 桌面端专属花活」

---

## 1. 亮/暗主题三档切换（System / Light / Dark）

**① AFFiNE 现象（证据）**
- 设置页 Appearance → Colour mode 提供 System / Light / Dark 三档；⌘K 命令面板也能直达「Change colour mode to Dark/Light」（实测面板条目）。
- 实测切到 Dark 后 `document.documentElement.colorScheme = "dark"`，编辑器底色 `rgb(20,20,20)`、header 同色；Light 下编辑器纯白、正文 `rgb(18,18,18)`。
- 主题是「令牌级」切换：整站颜色跟随，无闪烁跳变（截图 02/03 同界面亮暗对比）。

**② DataSail 现状**
- `frontend/src/index.css:14` 写死 `color-scheme: dark`，全站仅一套深色令牌（--bg0~--bg3 / --text 系列），无亮色覆盖层，设置页无主题选项。

**③ 改进方案**
- index.css 增加 `html[data-theme="light"]` 覆盖层：`--bg0:#f7f7f8; --bg1:#ffffff; --bg2:#f1f1f3; --bg3:#e8e8ec; --text:#1a1a1e; --text-2:#52525b; --text-3:#8e8e98; --border:#dcdce2`，其余令牌（accent/语义色/阴影）可原样复用——当前阴影为黑底设计，亮色下需把 `--shadow-*` 的黑色透明度降为 0.15~0.25。
- SettingsPage 新增「外观」卡片：Segmented 三档（跟随系统/亮/暗），写入 localStorage，`App.tsx` 启动时读值设置 `document.documentElement.dataset.theme` 并监听 `matchMedia('(prefers-color-scheme)')`。
- 侧栏/编辑器深色照片类素材少，风险可控；React Flow 画布已有深色覆盖（index.css:953），需补一条亮色 `.react-flow` 覆盖。

**④ 价值与成本**：价值高（用户第一眼感知的「好看」维度；AFFiNE 亮色是默认主视觉）；成本中（纯 CSS 覆盖层 + 一个设置项，改动面集中在 index.css，预计 1 个任务可完成）。

---

## 2. 设置页改「左分组导航 + 右内容区」大弹窗/整页

**① AFFiNE 现象（证据）**
- 设置弹窗实测 900×680：左侧 225px 分组导航（`bg:#F4F4F5`，General：Appearance/Editor/Keyboard shortcuts/Meetings/Beta…；Workspace：Preference/Properties/Members/Integrations/Storage/Embedding），右侧内容区（`bg:#FBFBFC`），弹窗整体 `radius:12px`、双层柔和阴影（`0 0 30px rgba(75,75,75,.2) + 0 0 4px rgba(75,75,75,.3)`）。
- 每个设置项是「标题 + 说明 + 控件」三段式行布局（如 Appearance settings → Theme / Colour mode / Display language…），信息密度高但不拥挤（截图 02/03）。

**② DataSail 现状**
- `frontend/src/pages/SettingsPage.tsx` 单列卡片堆叠（个人资料 / 修改密码等 `card grid gap-4 p-5`），无分组导航；`ui.tsx:352` Modal 默认宽 420，无 900 级大弹窗先例。

**③ 改进方案**
- SettingsPage 改左右分栏：左 200px 竖向分组菜单（账号 / 外观 / 默认配置 / 安全），右内容区，`md` 断点以下折叠为顶部横向 Segmented。
- 复用现有 `.card` + `ui.tsx Segmented`，不引入新组件；分组菜单项用现有 `linkCls` 风格（App.tsx:223）。
- 弹窗类如需大尺寸，`Modal` 组件加 `width` 透传（已支持）并补 `max-w-[calc(100vw-48px)]` 防窄屏溢出。

**④ 价值与成本**：价值高（设置页是「是否专业」的显性指标，AFFiNE 的左右分栏让 20+ 项设置不再滚动深渊）；成本中（单页面改造 + Modal 小改）。

---

## 3. 全局 ⌘K 命令面板（页面跳转 + 常用动作 + 快捷键提示）

**① AFFiNE 现象（证据）**
- 实测 ⌘K（`slider-bar-quick-search-button`）弹出 640×490 命令面板：顶部文档搜索（带相对时间副行），下方分组动作列表——Go to all docs / Go to Settings `⌘,` / Go to trash / Change colour mode to Dark / New page / New edgeless / Collapse left sidebar / 语言切换等 40+ 项，每项右侧 kbd 快捷键提示。
- 面板即搜即滤，回车直达；是从任意页面发起导航/动作的统一入口（DOM: `cmdk-quick-search` / `cmdk-label` 分组）。

**② DataSail 现状**
- 编辑器内已有 F2「节点搜索定位」（Ctrl/Cmd+F 浮层，FlowEditorPage.tsx:444）与 Ctrl/Cmd+S 保存、Ctrl/Cmd+Enter 试运行、Ctrl/Cmd+Shift+S 发布（FlowEditorPage.tsx:659-672）；但**全局**没有 ⌘K：列表页→编辑器→设置之间的跳转只能点导航。

**③ 改进方案**
- 新建 `frontend/src/components/CommandPalette.tsx`：复用 `ui.tsx Modal` + 现有 `Input` 样式；数据源 = `NAV`（App.tsx:152）+ 常用动作（新建流程/去设置/切主题/发布快捷键提示）；`App.tsx` 挂 ⌘K 全局监听（编辑器内让位于 F2 搜索，与现有快捷键互斥约定一致）。
- 动作项右侧显示 kbd 提示（复用 index.css:231 的 `kbd` 样式），面板列表用 `ds-pop` 入场、`max-h` 内滚动。

**④ 价值与成本**：价值高（AFFiNE 最被称道的交互之一；中型工具 10+ 页面后是导航刚需）；成本中（一个新组件 + App 级快捷键，无后端改动）。

---

## 4. 列表行高/信息密度：42px 行 + 相对时间 + 分组标题

**① AFFiNE 现象（证据）**
- All docs 列表实测：`doc-list-item` 行高 42px，标题 `14px/500`（`#e6e6e6` 暗色），副行显示相对时间（"1h ago"）；按「Today / 更早」日期分组，组头 12px 次级色；行图标 20px 细线条（截图 04）。
- 信息密度：一行 = 图标 + 标题 + 更新时间 + 行尾操作（收藏/更多），无边框分隔（hover 才出底色），靠行距而非线框分区。

**② DataSail 现状**
- `FlowsPage.tsx` 卡片网格 3 列（`grid gap-3 sm:grid-cols-2 lg:grid-cols-3`），卡片内信息多但行高松散；`DashboardPage.tsx:19` 已有 `formatTime` 相对时间函数（刚刚/N 分钟前/N 小时前），但列表页未用。
- `index.css:452 .tbl` 表格行高 9px padding，偏紧凑；`doc-list` 无日期分组概念。

**③ 改进方案**
- FlowsPage 卡片副行改用 `formatTime`（挪到 `lib/` 共享），去掉绝对时间戳；DataSourcesPage 表格行 padding 9px→10px、行高对齐 40px+。
- 列表页可选「紧凑列表视图」切换：行 = 状态图标 + 名称(14px/500) + 相对时间 + 标签 chips，hover 出操作按钮——与卡片视图共存（Segmented 切换），参考 AFFiNE 行高 42px。

**④ 价值与成本**：价值中高（列表页是高频页面，相对时间 + 行距直接影响扫读效率）；成本低（函数复用 + 少量 CSS）。

---

## 5. 侧边栏信息架构：分组 + 空态文案 + 常驻搜索（不照搬全侧栏）

**① AFFiNE 现象（证据）**
- 左侧 248px 侧边栏（实测）：顶部工作区卡（30px 高、4px 圆角）+ 常驻搜索框（196×30、4px 圆角、pad 0 12px 0 8px）；中间分组：All docs / Journals / Intelligence / Settings（主项 30px 行、4px 圆角、14px 字号、20px 图标），Favorites（空态 12px 灰字 "No favorites"）、Organize（First Folder/Tags/Collections，可折叠 `category-divider-collapse-button`）；底部 Trash / Import / Template（截图 01/05）。
- 分组折叠、空态文案、每组分隔线——侧栏 248px 装下 20+ 入口而不乱。

**② DataSail 现状**
- `App.tsx:152` 顶部 52px 玻璃导航平铺 9 个入口（7 主项 + 管理员 2 项），无分组、无空态、无搜索框；`inEditor` 时整个导航隐藏（App.tsx:222）。

**③ 改进方案**
- 不照搬左栏（顶部导航已适合中型工具），但学三点：① 管理员项（用户管理/审计日志）收进「更多 ▾」折叠组，主栏只留 7 项；② 列表页顶部加常驻搜索框（页面内已有 filter 的保留，缺搜索的页面补上）；③ 全局搜索框兼作 ⌘K 入口（右侧 kbd 提示 ⌘K，与第 3 条联动）。
- 空态文案规范：EmptyState 的 description 保持一行内，次级 12px 灰字（index.css:621 已符合）。

**④ 价值与成本**：价值中（导航收敛 + 搜索可达性）；成本低-中（App.tsx 折叠菜单 + 各页搜索框，无布局重构）。

---

## 6. 编辑器标题行微调 + 空画布「模板徽章」引导

**① AFFiNE 现象（证据）**
- 编辑器 header：`title-edit-button` 标题 16px/500 可点击改名，右侧 24×24 图标按钮组（pin/信息/下拉）+ Share 按钮（71×32，主色底）；空文档底部 `starter-bar`：一排胶囊徽章（Start With AI / Template / Bi-Directional Links / Edgeless，16px、pad 4px 12px），点击即插入对应内容（截图 05 + DOM: starter-bar / template-docs-badge）。
- 空状态不是「一句文案」，而是「可点击的下一步」——这是空态设计的关键差异。

**② DataSail 现状**
- `FlowEditorPage.tsx:1036` 标题栏已达标（返回/名称点击改名/版本徽章/备注悬停）；`EmptyState.tsx` 已有 icon+title+description+action，FlowEditorPage 空画布有引导光晕（index.css:918 `ds-guide-glow`）。
- 缺的是「模板/场景快捷入口」：新用户进编辑器不知道从哪下手。

**③ 改进方案**
- FlowEditorPage 空画布 EmptyState 的 `action` 区扩展为徽章行：复用 `TemplatePickerModal` 入口 + 「导入 .flow.json」+ 「查看示例」三个胶囊按钮（16px 圆角胶囊，hover 变 border-strong）。
- 标题行字号 15→16px、操作图标热区统一 24px（当前 20px 左右），与 AFFiNE 对齐。

**④ 价值与成本**：价值中（空画布引导直接影响新用户转化）；成本低（EmptyState action 复用 + 两处样式微调）。

---

## 7. 图标尺寸阶梯统一（导航 16 / 操作 20 / 工具 14）

**① AFFiNE 现象（证据）**
- 实测：侧栏导航图标 20×20 细线条（lucide 风、stroke≈1.5-1.8、圆头），header 图标按钮 24×24（热区），画布内工具图标更小；全站同一套图标语言，大小按层级分级（截图 01/05）。

**② DataSail 现状**
- `App.tsx:58` IconBase 默认 15px/1.8（导航）、`DashboardPage.tsx:50` 统计卡 16px、`FlowEditorPage.tsx:2685` RIBBON_ICONS 14px——三处图标风格一致（都是 lucide 风手写 SVG）但尺寸各自硬编码，无统一阶梯。

**③ 改进方案**
- index.css 增加图标尺寸令牌：`--icon-nav:16px; --icon-action:20px; --icon-tool:14px; --icon-hotzone:24px`；App.tsx / DashboardPage / FlowEditorPage 的图标统一引用（或组件默认参数），导航图标 15→16px、编辑器标题区操作按钮热区补到 24px。
- 不动图标图形本身（已统一 lucide 风），只收口尺寸。

**④ 价值与成本**：价值中（视觉一致性是「合格→漂亮」的捷径）；成本低（令牌 + 4 处引用替换）。

---

## 8. 编辑器右栏 tab 体系（属性/大纲/日志 tab 化）

**① AFFiNE 现象（证据）**
- header 最右侧 5 个 24×24 tab 图标：chat / properties / journal / outline / frame（DOM: `sidebar-tab-*`，实测 24×24）；点开为 319px 右侧栏（属性面板 / AI chat 等），`sidebar-tab-content-*` 对应内容区。
- 侧栏 = 一个可切换的多页抽屉：不占主区宽度，按需展开（截图 02 右下角 properties 面板）。

**② DataSail 现状**
- `FlowEditorPage.tsx` 属性面板是左侧固定栏（`panelOpen` 开关，NodePalette + PropertyPanel 左右双栏），无「多页签切换」概念；运行日志/文档大纲等没有侧栏入口。

**③ 改进方案**
- PropertyPanel 区升级为「右栏 tab 容器」（属性 / 运行日志 / 检查项），tab 用 24px 图标 + tooltip，点开 280-320px 侧栏；复刻 AFFiNE `sidebar-tab-*` 结构（容器组件 + 内容区条件渲染）。
- 与现有 `panelOpen` 开关兼容：开关 = 收起全部 tab。

**④ 价值与成本**：价值中高（编辑器页信息组织更清晰，日志/体检不再另开弹窗）；成本中（容器重构 + 2 个新面板，纯前端）。

---

## 9. 弹窗阴影/圆角柔和化 + 动效克制

**① AFFiNE 现象（证据）**
- 设置弹窗实测：`radius:12px`，阴影为双层柔和灰（`0 0 30px rgba(75,75,75,.2)` + `0 0 4px rgba(75,75,75,.3)` + 1px 内描边）——不靠纯黑重影，靠「大范围低透明 + 小范围高透明」分层。
- 动效全程克制：面板 150-200ms 淡入/弹出，无霓虹渐变、无粒子；侧栏 hover 仅底色变化。

**② DataSail 现状**
- `ui.tsx:385` Modal 阴影 `0 32px 80px rgba(0,0,0,.7)` 偏重（黑 70%），遮罩 `bg-black/60 + backdrop-blur`；`index.css:86-94` 阴影体系偏「游戏感」（--shadow-high 黑 55% + glow 彩光）。
- 动效库（--dur 120/200/350ms + ds-* 关键帧）已克制，但 `.btn-primary:hover` 带 `--shadow-glow` 彩色光晕（index.css:375）。

**③ 改进方案**
- Modal/抽屉阴影改分层灰：`0 24px 64px rgba(0,0,0,.45), 0 2px 8px rgba(0,0,0,.3)`（深色主题下保留黑但降透明），亮色主题下自动转灰（与第 1 条联动：阴影令牌随主题换）。
- 彩色 glow 仅保留在「运行中/选中」等状态语义上（试运行描边、运行成功），普通 hover 去掉 glow 改 border-strong（`.btn-primary:hover` 的 `--shadow-glow` → `--shadow-low`）。

**④ 价值与成本**：价值中（光影层次是「漂亮」的 30%，改完立刻更稳）；成本低（阴影令牌 + 2 处类）。

---

## 10. 空态/引导文案规范：一句主文案 + 一行说明 + 可点击下一步

**① AFFiNE 现象（证据）**
- 空态三例：Favorites 空 = 12px 灰字 "No favorites"；chat 空 = 18px 标题 + 引导 chips；空白文档 = starter-bar 徽章行。共同点：**空态必有「下一步动作」，且动作是视觉主体**（DOM: `chat-panel-empty-state` 18px、`slider-bar-favorites-empty-message` 12px、`starter-bar`）。

**② DataSail 现状**
- `EmptyState.tsx` 结构已对齐（title+description+action+secondaryAction、虚线卡）；`FlowsPage.tsx:520/522/538` 多处已用（归档空态/搜索空态）；但部分页面仍用「loading 转空态」的无动作纯文案（如表格内 bare 空行只有一句灰字）。

**③ 改进方案**
- 规范：所有 `bare` 空行也补一个最小动作（「去创建」链接按钮，12px 次级样式）；统一空态标题 14px→15px、说明 12px 灰、动作按钮 `btn-primary`/`btn-ghost` 主次分明。
- 检查各页空态（ApiKeys/Schedules/Monitor/Docs）是否都有 action，缺的补上——只加按钮不加新组件。

**④ 价值与成本**：价值中（空态是「有没有被认真设计」的检查点）；成本低（逐页补 action，无结构改动）。

---

## 不建议学（中型项目红线清单）

| # | AFFiNE 特性 | 为什么不学 |
|---|---|---|
| 1 | AI 全家桶（Start With AI 徽章、Intelligence 侧栏、AI chat 面板、40+ AI 动作） | DataSail 无 AI 后端，做了是空壳 UI；等有真实能力再谈入口 |
| 2 | Edgeless 无限画布 + 文档画布双模式 | DataSail 本体就是画布工具（React Flow），再加文档模式是方向性漂移 |
| 3 | 侧栏噪声背景 / 半透明 UI 开关（noise background / translucent UI） | 纯桌面端花活，视觉收益低、主题矩阵翻倍 |
| 4 | Client border style（窗口边框圆角开关） | Electron 桌面端专属，DataSail 是 Web 应用 |
| 5 | 40+ 显示语言切换 | 本地化成本极高，用户仅中文团队 |
| 6 | 设置用 900×680 大弹窗而非整页 | AFFiNE 是文档应用（弹窗不破坏阅读流）；DataSail 是管理工具，整页设置更稳（我们学它的分组结构，不学弹窗形态） |
| 7 | 外部字体（Inter / Source Sans 3 / Poppins 等 8 字体栈） | DataSail 已决策系统栈 + PingFang（index.css:55 注释），加载速度优先，正确 |
| 8 | 时间戳精确到秒的完整日期副行（"Aug 10, 2026, 4:03:34 AM"） | 信息过载；DataSail 相对时间（刚刚/N 分钟前）更轻 |
| 9 | 全屏遮挡遮罩 + 居中浮层做普通列表操作 | 中型工具列表操作应就地完成（DataSail 已用抽屉/行内编辑），学 AFFiNE 弹窗风会倒退 |

---

## 附：证据索引

- 截图：`affine-ui-证据/01-编辑器页-亮色.png`（侧栏+header+标题行+starter-bar）、`02-设置弹窗-亮色.png`（左分组导航+右内容区）、`03-设置弹窗-暗色.png`（暗色主题对比）、`04-All-docs列表.png`（42px 行+相对时间+日期分组）、`05-编辑器-亮色-侧栏.png`（侧栏全貌）
- DOM 实测值来源：CDP eval computed style（侧栏 248px / 行 30px·4px 圆角 / 搜索框 196×30 / header 52px / 右 tab 24×24 / 属性栏 319px / 设置弹窗 900×680·12px 圆角·#FBFBFC / 命令面板 640×490 / All docs 行 42px·14px/500）
- AFFiNE 版本：v0.27.3（macOS arm64，Electron 39.8.6）
