# AFFiNE 参考分析素材包（父卡基础工作产物）

> 本目录由父卡 t_19f47b30 建立，供 AFFiNE 借鉴分析子卡使用。所有路径为绝对路径，子卡 worktree 可直接读取。

## AFFiNE 本体

- 版本：v0.27.3（macOS arm64，Electron 39.8.6，仅此一个平台，未构建任何东西）
- 安装：/Applications/AFFiNE.app（393M）
- 安装包：~/Downloads/AFFiNE/affine-0.27.3-stable-macos-arm64.dmg（152M）
- 用户数据：~/Library/Application Support/AFFiNE/（8-10 曾备份为 AFFiNE.bak-*）
- 应用是**托盘应用**：窗口被关后 `open -a AFFiNE` 不重建窗口（只有托盘图标）。要窗口：
  - 最可靠：直接命令行带调试端口启动（见下），CDP 可无窗口驱动（headless 不行，但窗口会自动建）
  - 或删掉/移走 ~/Library/"Application Support"/AFFiNE 后首次启动必现欢迎窗口（首次启动状态）

## 当前运行状态（2026-08-10 02:5x）

- 已用 `--remote-debugging-port=9222` 后台启动，CDP 端口 **9222** 应该还活着：
  `curl -s http://127.0.0.1:9222/json/list`
  若不在：`/Applications/AFFiNE.app/Contents/MacOS/AFFiNE --remote-debugging-port=9222 > /tmp/affine-cdp.log 2>&1`（后台）
  注意：单例锁——若已有实例在跑，新实例会退出并唤活旧实例（但旧实例没开调试端口就没办法，此时先 killall AFFiNE 再启动）。
- 页面目标：主页面 title 含 "Getting Started · AFFiNE"（assets://./workspace/...）；另有 background-worker / shell 页面，驱动时跳过。

## 驱动与取证工具（已验证可用）

### 1) cdp.py — 裸 CDP 驱动（首选，后台无焦点，不打扰用户）
```
cd /Users/litz/codespace/DataSail/.worktrees/t_19f47b30/affine-ref
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py list     # 列页面
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py text    # UI 全文
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py eval "<js>"   # 任意 JS
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py click '<css>' # 点击
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py shot out.png  # 截图
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py key "Meta+k"  # 键盘
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py drag x1 y1 x2 y2  # 拖拽（画布平移）
env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py wheel dx dy # 滚轮
```
依赖 DataSail venv 的 websockets 17（已装）。注意：CDP 是 Electron 内置协议，页面截图 = 所见即所得（含像素），比 screencapture 干净。

### 2) ocr.swift — 截图 OCR（视觉模型 400 故障期的替代“眼睛”）
```
swift /Users/litz/codespace/DataSail/.worktrees/t_19f47b30/affine-ref/ocr.swift <png路径>
```
macOS Vision 框架 OCR，中英双语。任何截图（CDP 或 screencapture 产物）都能转文本。

### 3) 窗口截图（无 CDP 时）
- 找窗口：`swift -e 'import CoreGraphics; let list = CGWindowListCopyWindowInfo([.optionAll], kCGNullWindowID) as! [[String:Any]]; for w in list { if let owner = w[kCGWindowOwnerName as String] as? String, owner.contains("AFFiNE") { print(w[kCGWindowNumber as String] ?? "") } }'`
- 截图：`screencapture -x -o -l <windowid> out.png`

## 已有参考截图（父卡抓取）

| 文件 | 内容 |
|---|---|
| 03-editor.png | 页面模式（page）：左侧边栏（All docs/Journals/Settings/Favorites/Organize/Tags/Collections/Trash/Import/Template）+ Getting Started 文档 + 右上 Share/Info |
| cdp-02-edgeless.png | edgeless 画布模式：文档内容转为画布浮层便签 + "Canvas Operation" 提示 |
| 01-main.png / 02-dialog.png | 首启欢迎窗口/弹窗（价值低，可忽略） |

## 已发现的 DOM 结构要点（data-testid 体系，分析素材）

- 页面/画布切换：`switch-page-mode-button` / `switch-edgeless-mode-button`（header 内）
- header：`title-edit-button`、`pin-button`、`header-info-button`、`header-dropDownButton`、`local-share-menu-button`
- 侧边栏：`app-sidebar`、`slider-bar-quick-search-button`（⌘K 搜索）、`sidebar-new-page-button`、`all-pages`、`slider-bar-journals-button`、`trash-page`、`slider-bar-import-button`、`sidebar-template-doc-entrance`
- 右栏标签页：`sidebar-tab-chat` / `sidebar-tab-properties` / `sidebar-tab-journal` / `sidebar-tab-outline` / `sidebar-tab-frame`
- AI：`ai-chat`、`ai-chat-tabs`、`ai-onboarding`、`read-foreign-language-article-with-ai`、`tidy-an-article-with-ai-mindmap-action`、`add-illustrations-to-the-article`、`complete-writing-with-ai`、`freely-communicate-with-ai`
- edgeless 画布：`edgeless-note-container`（页转画布后文档变便签）、`edgeless-embed-synced-doc-*`（嵌入同步文档）、`edgeless-page-block-header`
- 页面编辑器：`page-editor-blank`、`editor--<id>`、`outline-block-preview-*`（大纲预览）

## 环境坑（务必遵守）

1. **视觉模型（vision_analyze）当前 400 故障**——一切“看图”用 ocr.swift 转文本，或 cdp.py shot 后 OCR。
2. **cua-driver（computer_use）对 Electron 的 AX 树不可用**（som/ax 模式匹配不到窗口）——不要用它驱动 AFFiNE，用 CDP。
3. Playwright connect_over_cdp 对 Electron 39 握手超时——用裸 CDP（cdp.py）。
4. 用户可能正用这台 Mac（DataSail 桌面应用在前台）——CDP 驱动是后台安全的；**不要** `open -a` 抢焦点、不要动用户窗口。
5. 若 9222 端口被占/连接失败：检查 /tmp/affine-cdp.log；重启流程 = killall AFFiNE → 后台启动带端口 → sleep 12 → curl 验证。
6. 所有命令用 `env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3`（全局 PYTHONPATH 撞 pydantic）。
7. GitHub 访问需要 export https_proxy=http://127.0.0.1:7890（本任务一般用不到）。

## 对照对象（DataSail 现状）

- 画布：frontend/src/components/FlowCanvas.tsx（@xyflow/react 12.11 React Flow）+ FlowNodeCard；画板工程历史：Run12 画布大改、P0-3 视口、C8 右键菜单、C9 便签节点
- UI：frontend/src/index.css（Run16 设计基座 997 行）+ components/ui.tsx + EmptyState
- 编辑器页：frontend/src/pages/flow/FlowEditorPage.tsx（工具栏/节点库/属性面板/双轨）
- 交互：文字变/图片变/流程变角色（节点类型转换）、⌘K 搜索（F2 做过 Ctrl/Cmd+F 节点搜索定位）
