# Run16 UI 一致性复查（audit-run16-ui）

- 日期：2026-08-10
- 范围：INTEG 合并后 main 上的 Run16 新增 UI（git log da40b7c..main）
- 对象：设置页(S1) / 运行详情抽屉(S2) / API Key 到期预警(S3) / 便签节点(C9) /
  校验节点面板(E1) / 窗口函数面板(E2) / AI 生成对话框(E4) / 关于弹窗(O1) /
  官网落地页(O2) / 画布右键菜单(C8) / 在线调试台回归
- 基线：Run15 确立的全站设计语言（index.css T1 令牌 + ui.tsx 控件库 +
  Skeleton/EmptyState/Toast + .btn-dialog 弹窗按钮 + .badge-* 徽章）
- 验证：Playwright 实测 1280×800 / 1440×900 双视口；脚本 `scripts/audit_run16_ui.py`
  （42 项断言，运行前置：backend:8000 + frontend:5174）

---

## P0（已就地修复）— 1 条

### P0-1 页面级 fixed 遮罩被 .ds-fade-in 层叠上下文困在顶栏之下
- 文件：`frontend/src/lib/motion.tsx:67`、`frontend/src/index.css:837-839`（两处同源）
- 问题：路由页包装层 `main > div.ds-fade-in`（App.tsx:344）的
  `animation: ds-fade-in … both` 因 fill-mode=both 永久保留 opacity 动画的
  **层叠上下文（stacking context）**，导致页面内所有 `fixed z-[100]` 遮罩/抽屉
  被限制在包装层内，实际渲染在顶栏（`z-20`）**之下**。后果（Playwright 实测）：
  1. 运行详情抽屉/调试台的关闭 ✕ 按钮（右上角 y≈16~30）恰好被顶栏右侧
     「退出登录」按钮覆盖——点 ✕ 会**误触发退出登录**；
  2. 遮罩点击关闭在顶栏条带（顶部 52px）失效，点击命中顶栏元素；
  3. 顶栏区域不被遮罩压暗，弹层视觉上「没盖全屏」。
- 影响面：Run16 的运行详情抽屉（S2）、在线调试台（DebugDrawer）、以及所有
  页面内渲染的 Modal 系弹层（AI 对话框/确认框等，仅顶栏条带不压暗）。
  与 FlowsPage.tsx:498 已有注释记载的「T3 ds-slide-up fill-mode 保留 transform
  困住 Menu 弹层」为同一 bug 类，本次修的是页面包装层这一处。
- 修复：两处 `.ds-fade-in` 去掉 `both`（动画无 delay、结束态即自然态，视觉无差），
  并加注释说明原因。修复后实测：顶栏被遮罩压暗、✕ 可点且不再触发退出、
  遮罩点击在任意位置可关闭。
- 验证：`probe_verify_fix.py` 三段断言全过；`audit_run16_ui.py` 42/42。

## P1（已就地修复）— 4 条

### P1-1 关于弹窗页脚按钮自造样式，未用 .btn-dialog
- 文件：`frontend/src/components/AboutDialog.tsx:77-86`
- 问题：页脚「关闭/检查更新」手写 `rounded-md border-[#333338] bg-[#232327] …` /
  `bg-[#3b82f6] hover:bg-[#2563eb]`，而全站弹窗页脚按钮标准类是
  index.css 的 `.btn-dialog` / `.btn-dialog-primary`（ShareDialog 等已用）；
  自造样式与标准类有细微差异（padding/圆角/文字色 #d4d4d8 ≠ --text-2）。
- 修复：改回 `btn-dialog` / `btn-dialog btn-dialog-primary`。

### P1-2 AI 生成弹窗页脚按钮自造样式，未用 .btn-dialog
- 文件：`frontend/src/pages/flow/FlowEditorPage.tsx:2983-2995`
- 问题：与 P1-1 相同（「取消/上画布」手写 hex 样式）。
- 修复：改回 `btn-dialog` / `btn-dialog btn-dialog-primary`。

### P1-3 关于弹窗 / 运行详情抽屉 / 设置页硬编码色值，未用 T1 令牌
- 文件：`frontend/src/components/AboutDialog.tsx:91-98`、
  `frontend/src/components/RunDetailDrawer.tsx`（全文件约 20 处）、
  `frontend/src/pages/SettingsPage.tsx:132-134,182,228,238-239,251-252`
- 问题：Run16 新 UI 直接写死 `#333338 / #232327 / #151517 / #2b2b31 /
  #e4e4e7 / #a1a1aa / #6f6f78` 等，而设计基座要求统一引用
  `var(--border) / var(--bg2) / var(--bg0) / var(--bg-input) / var(--text) /
  var(--text-2) / var(--text-3)`（对照：Run15 的 MonitorPage RunDetailDialog
  同款信息区全部用令牌）。硬编码值虽与令牌同色，但主题化/维护会漂移。
- 修复：全部替换为令牌类（保留语义色徽章文字 #93c5fd/#fca5a5/#fcd34d 与
  JSON 预览 #d4d4d8，这两类与全站 .badge-* / DebugDrawer 约定一致）。
  注意：`bg-[var(--bg2)]/60` 在 Tailwind v4 下不生成（opacity 修饰符不作用于
  var() 任意值，静默失效），改用 `bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)]`。

### P1-4 画布右键菜单 / 窗口函数 / 校验节点面板整体合格（复核项）
- 文件：`frontend/src/components/FlowCanvas.tsx:1904-2070`（右键菜单）、
  `frontend/src/components/PropertyPanel.tsx:1454-1609 / 2169-2254`
- 结论：右键菜单与 ui.tsx Menu 面板样式逐字一致（圆角/毛玻璃/ds-pop/令牌类），
  属因需支持图标与固定定位而合理的同款重实现，不列问题；窗口函数/校验节点
  面板复用 SelectField/MultiSelect/Segmented/btn 体系，合格。

## P2（仅列清单，未改）— 4 条

### P2-1 API Key 到期预警条色值用内联 rgba，未走令牌
- 文件：`frontend/src/pages/ApiKeysPage.tsx:205-207,215`
- 问题：预警条 `style={{ background: 'rgba(245,158,11,0.1)', borderColor:
  'rgba(245,158,11,0.5)' }}` + `text-[#fbbf24]`，与令牌 `--warn-soft` 系
  略有出入（#fbbf24 vs badge-amber 的 #fcd34d）。
- 建议：改用 `var(--warn-soft)` / `var(--warn)`，文字色统一 badge-amber 的
  #fcd34d；行内预警样式抽 `.alert-warn` 公共类。

### P2-2 便签节点卡片底色 #26262b 非令牌值
- 文件：`frontend/src/components/FlowNodeCard.tsx:200`
- 问题：`bg-[#26262b]/95` 与令牌 `--bg2 (#232327)` / `--bg3 (#2b2b30)` 均不同，
  是画布卡片族里唯一偏离底色的节点（便签刻意做「纸感」可理解，但仍是裸值）。
- 建议：改用 `var(--bg2)` 或就近 `var(--bg3)`，纸感由 NOTE_COLORS 底色承担。

### P2-3 右键菜单/缩放控件与 ui.tsx Menu 存在同款样式重复
- 文件：`frontend/src/components/FlowCanvas.tsx:1906-1952,2007-2070`、
  `frontend/src/components/FlowCanvasOverlays.tsx:18-52`
- 问题：与 ui.tsx Menu 面板 class 字符串完全重复（PANEL_CLS 未导出）。
- 建议：ui.tsx 导出共享 `PANEL_CLS / BTN_PRIMARY_CLS / BTN_SECONDARY_CLS`，
  FlowCanvas/FlowCanvasOverlays 引用之，消灭双份维护（P1-1/P1-2 已改走
  .btn-dialog，此项为同类收尾）。

### P2-4 设置页无独立 loading 态
- 文件：`frontend/src/pages/SettingsPage.tsx:153,163-176`
- 问题：资料 Tab 加载期仅用 disabled + placeholder「加载中…」，未用
  SkeletonBlock（全站其它页均有 loading 态）。
- 建议：loaded=false 时渲染 2-3 个 SkeletonBlock（与 RunDetailDrawer 同款），
  避免误以为表单可编辑。

## 结论

- P0：1 条，已修复（层叠上下文困遮罩，含误触发退出登录的严重交互缺陷）。
- P1：4 条，已修复（弹窗按钮复用 .btn-dialog、硬编码色值令牌化）。
- P2：4 条，仅记录（预警条色值 / 便签底色 / 共享类收尾 / 设置页 loading）。
- 回归：前端 tsc -b + vite build 通过；后端 pytest 460 passed；
  INTEG 综合冒烟 29/29、0 JS 错误；Run16 UI 实测脚本 42/42
  （含双视口 1280×800 与 1440×900 无横向滚动、弹窗/抽屉/菜单不超视口、
  遮罩点击/Esc 关闭、关于/AI 弹窗几何合规）。
- 新增脚本：`scripts/audit_run16_ui.py`（可重复执行的 UI 一致性回归，前置
  backend:8000 + frontend:5174，自带建数/清理）。
