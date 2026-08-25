# Changelog — DataSail 数帆

> 版本号以 backend APP_VERSION 为单一来源（1.5.0），各端展示版本一律从后端读取，不在多处硬编码。
> 变更记录按语义化版本组织（MAJOR.MINOR.PATCH），发布规范见 [docs/versioning.md](docs/versioning.md)。

## [1.5.0] — 分叉收口合并 × 收集/画布/桌面自愈批次（2026-08-26）

> **版本公案**：8-23 定档后 main 分两线并行——远端线于 8-25 以 **v1.4.0** 发布「orgspace 组织空间」（tag 与 GitHub Release 保持原样不改名）；本地线不知情，将 P11 收集批次编为 1.4.0、画布修复编为 1.4.1（均未 push、未打 tag、未发布）。两个 1.4.0 就此并存。
> **收口决定**：历史不改写、已发布的 v1.4.0 不动；本合并点统一顺延定版 **1.5.0**，此后版本自此顺延。本地线以下变更随本版首次发布：

### Added

- 表单模板市场：发布 / 发现 / 安装社区模板（P11-1）
- 表单一键克隆：深拷贝 definition/settings/theme → 草稿副本（P11-2）
- 表单使用统计面板：使用量 / 完成率 / 平均耗时 / 14 天趋势 / 状态分布（P11-3）
- 表单回收站：软删除 + 30 天自动清理 + 恢复（P11-4）
- 开发契约铁律片段库：规则页面 + 19 条规则 + 路由接线（铁律 P1）
- 桌面端后端自愈（Run47-A）：健康探测 → 本地定位 → 自动拉起后端子进程
- Clash 代理劫持修复（Run47-B）：loopback 判定直连，系统代理不再劫持桌面壳对本地后端的请求

### Fixed

- 便签节点纯黑底色：底色改取 NOTE_COLORS 同源色板（黄/粉/蓝/绿正常显示）
- 桌面 App 节点库拖入画布失效：主窗口 dragDropEnabled: false 关闭 Tauri 原生拖放拦截

### Changed

- 「关于」弹窗重构（AboutDialog 组件重写）
- 本地线曾做的侧栏导航原型未随本版保留：orgspace 线的移动抽屉导航（M1）为最终形态

---

## [1.4.0] — orgspace 多端互联 · 组织空间（2026-08-25）

> 本轮主题：从「单人工具」升级为「组织协作平台」。20 张看板卡（P1-P4 四 Phase + X 特色波次）连夜迭代收官。
> 回归全绿：pytest 五批 154 绿 + tsc/vite build + jest 283/283 + 三端联调冒烟（X4 E2E 脚本 35/35）。

### Added

- **组织空间**：创建组织、四角色体系（owner/admin/editor/viewer，角色挂成员关系行）、成员管理、邀请链接闭环（生成/预览/接受/撤销，令牌仅存哈希）
- **多端互联**：`X-Org-Id` 请求头承载组织上下文；Web / 桌面(Tauri WebView 自动继承) / 手机(RN 切组织器) 三端同一后端同一 API
- **数据归属**：七张资源表补 `org_id` 列——NULL=个人空间（存量行为零变化），组织资源成员共享
- **改动记录**：change_log 全量留痕（谁在何时改了什么），人话摘要+字段级 diff，时间线页面按实体/操作者筛选
- **邀请二维码 + RN 深链**：`datasail://invite/{token}` 扫码直达手机端入组
- **SSE 组织事件广播**：member.joined/left、resource.changed 实时推送，NotificationCenter 免费接收
- **组织资源总览页**：一页看全组织流程/数据源/表单分布与最近改动
- **转让/删除闭环**：owner 转让降级保护、删除组织资源归还创建者个人空间
- **我的设备**：设置页查看多端会话设备标签，单独下线任意一端
- E2E 冒烟脚本 `scripts/e2e_orgspace.py`（35 断言，INTEG 门禁复用）

### Security

- 越权硬门槛全覆盖：viewer 写 403、非成员 404、伪组织头 404（pytest 断言固化）
- 邀请令牌 sha256 存储、权限变更 audit_logs+change_log 双轨审计

---

## [1.3.2] — Run53~Run54 批次（用例回归闭环 × 资产与查数体验 × 分享治理）

> 2026-08-15 定档发布。对应 v1.3.1 之后合入 main 的 Run53、Run54 两轮功能批次。
> 回归全绿：1937 pytest + 5 脚本 116 断言 Playwright 冒烟 0 FAIL + tsc/vite build 通过。

### Added

- 测试用例「采纳本次运行结果为期望」：回归失败后一键更新期望，免手抄 JSON（Run53-A）
- 文件资产下载：单文件 + 批量 zip（Run53-B）
- 表数据预览搜索过滤 + 查看更多（Run53-D）
- 测试用例列表搜索与结果筛选（Run54-A）
- 测试用例行内「编辑」入口：改名/改参数/改期望（Run54-B）
- 表数据预览列排序：表头 升序→降序→取消 三态循环 + ▲/▼ 指示（Run54-C）
- 回归失败项一键重跑：汇总条「重跑失败 N 项」，逐条 run 合并汇总，失败不中断（Run54-D）
- 分享链接批量撤销：多选勾选 + 批量撤销端点 + 过期分享高亮展示（Run54-E）

### Changed

- SQL 节点数据源下拉搜索：数据源一多选错靠翻（Run53-C）
- 节点库常用优先：常用节点置顶（Run53-E）

---

## [1.3.1] — 编辑器面板/画布视觉精修 + 知识工作区方案

> 2026-08-13。不改流程/开放端口语义；前端视觉与方案文档。

### Changed

- 节点库：条目左侧类型色条、图标底、搜索空态、底栏分层
- 属性面板：节点图标头、空态/连线头部分层、底栏分层
- 画布：主题化点阵/网格、底部状态条（节点/连线/选中/缩放）、空画布与首次提示改令牌色、折叠页签顶光、边缘晕影
- 编辑器顶栏/功能区描边与令牌对齐
- 脱敏列提示由锁形 emoji 改为 SVG 图标

### Added

- 知识工作区步进方案（多文档）：`docs/knowledge-workspace/`（AFFiNE 开源边界、现有接口盘点、数据主权、P0–P4 路线、API 草案）

---

## [1.3.0] — 对应 Run19~Run41 批次（基础深化 × 安全加固 × 数据能力 × 体验动效 × 桌面端）

> 本版本对应 v1.2.0（Run18.19）之后合入 main 的全部功能批次：Run19~Run41 共 23 轮
> （各轮主题与回归数字见 docs/轨迹日志.md 的对应「落地结果」段）。
> 回归全绿（1517 pytest + 5 脚本 122 断言 Playwright 冒烟 0 FAIL + tsc/vite build）后定档发布。

### Added

- **Run19 基础功能深化（6 卡）**：DocsPage 全文搜索 / 分享有效期可配置 / 路由 404 页 / CHANGELOG 升版 1.2.0 / 工作台定时任务区块 / 用户用户名搜索
- **Run20 基础功能深化细化（6 卡）**：用户 8/11 评论定向「基础功能深化细化」——编辑器/表格/列表体验补齐第一波
- **Run21（5 卡）**：结果表格列排序 / 数据源批量测试连接 / 列表检索与批量操作补齐
- **Run22（5 卡）**：调度列表批量「立即执行」/ 设置页数据保留 / 列表检索深化
- **Run23（5 卡）**：调度列表搜索与状态筛选 / 列表检索与批量操作补齐
- **Run24（5 卡）**：结果表格行内搜索 / 列表检索收官 + 数据洞察
- **Run25（5 卡）**：编辑器/表格/列表体验补齐——「是/否」连线标签 / 全屏编辑 / 结果表格列显隐 / 数据源表头排序 / 空状态引导
- **Run26（5 卡）**：基础操作体验补齐——通知单条删除 / 投递日志分页 / cron 人类可读描述 / 全局加载态统一 / 调度参数即时校验
- **Run27（5 卡）**：开放性与可靠性深化——DB 级多实例运行互斥 / 运行历史批量清理 / 流程列表卡片·列表视图切换 / 试运行结果面板全屏 / 开放端口下架恢复
- **Run28（5 卡）**：数据洞察与运维体验深化——工作台风险与待办区块 / API Key 调用明细下钻 / 运行重跑支持修改入参 / 登录会话时长可配置 / 运行历史关键词筛选
- **Run29（5 卡）**：安全加固 × 数据洞察 × 细节体验——登录失败锁定保护 / 失败原因 Top 聚合 / 用户列表最近登录列 / 分享链接访问统计 / API Key IP 白名单
- **Run30（6 卡）**：安全 × 可靠性 × 表格与检索——用户删除级联 / 结果表数值汇总 / Cmd+K 打开流程 / 用户最近登录 IP / 分享链接访问码保护 / 调度连续失败自动暂停熔断
- **Run31（6 卡）**：编辑与检索体验深化——SQL 编辑器表名·字段自动补全 / 审计日志关键词搜索 / 运行历史表格排序 / 流程标签分类与筛选 / 通知偏好设置 + 浏览器系统通知 / 数据源复制快速克隆
- **Run32（6 卡）**：调试体验 × 安全可观测 × 工程细节——SQL 节点参数自动提取 / 运行节点最终 SQL 回显 / 节点禁用与跳过 / 开放端口调用审计落库 / Webhook 投递日志筛选与失败详情 / 调度运行统计
- **Run33（6 卡）**：UI 动画与显示（用户 8/12 评论定向）——画布小地图可拖拽重定位 / 连线端点拖拽重连 / 通知中心新消息滑入动画+未读强调 / 画布左右面板开合动画 / 试运行执行中画布反馈 / 列表页 T3 动效统一接入
- **Run34（5 卡）**：桌面端体验 × 工程细节——桌面端系统通知接通（Tauri 插件）/ 桌面端后端地址可视化配置 / SQL 编辑器格式化按钮 / 流程批量打标签 / 运行详情错误一键复制
- **Run35（6 卡）**：数据能力 × 消息推送 × 列表效率——通知节点 / 分享参数化运行 / 开放端口字段投影 / API Key 多流程绑定 / 流程列表排序 / 调度级失败通知开关
- **Run36（5 卡）**：安全 × 可靠性 × 数据可用性——管理员强制下线 / Webhook 投递失败手动重试 / 通知中心关键词搜索 / 审计日志手动清理 / 结果表大数据渲染保护
- **Run37（5 卡）**：导出能力 × 调试可观测 × 分享治理——结果导出 Excel xlsx / SQL 最近使用历史 / Webhook 投递详情 payload 回显 / 过期分享清理 / 导出入口统一
- **Run38（5 卡）**：数据接入 × 表达式能力 × 导入体验——HTTP 节点分页抓取 / CSV·Excel 编码支持 / 表达式内置函数库扩展 / 流程导入预览确认 / 存为模板
- **Run39（5 卡）**：数据消费端 × 可靠性 × 桌面延续——开放端口限流响应规范化（Retry-After/X-RateLimit-*）/ Webhook 连续失败自动停用熔断 / HTTP 节点 SSL 验证开关 / 桌面端开机自启 / 数据源连接超时配置
- **Run40（6 卡）**：执行能力 × 智能辅助 × 数据源与合规——受限脚本节点 Python 沙箱 / AI 运行调优建议 / 调度时区可配置 / SQL Server 方言扩展 / 结果列数据脱敏 / webhook 投递记录保留策略
- **Run41（5 卡）**：安全深化 × 编排 × 平台可配置——TOTP 两步验证 + 我的活跃会话 / 调度下游链（成功触发下游流程）/ 开放端口用户维度限流阈值可配置 / 调度运行行数差异告警（数据对账通知）/ 通知按流程订阅

---

## [1.2.0] — 对应 Run17.5/18/18.5 + AFFiNE 借鉴批 + Run18.19 批次（运维治理 × 实时通道 × 画布体验 × 数据安全）

> 本版本对应 v1.1.0（Run17）之后合入 main 的全部功能批次：Run17.5（H1-H5 五卡）、Run18（I1-I5+R3 六卡）、
> AFFiNE 借鉴批（11 卡）、Run18.5（J1-J4/K1-K3/L1-L5/M1-M4 十六卡）、Run18.19（U1/U2/B5/W1/W2/W3/W4/X1/X2+R3 十卡），
> 共 48 张卡，功能明细见 docs/轨迹日志.md 的 Run 17.5 / Run 18 / AFFiNE 借鉴批 / Run 18.5 / Run 18.19 落地结果各段。
> 回归全绿（699 pytest + 多脚本 Playwright 冒烟 0 JS error + tsc/vite build）后定档发布，
> 正式解决 INTEG18.5 遗留 1「CHANGELOG 未升版——版本定档并入下次版本卡」。

### Added

- **Run17.5 运维补充（H1-H5）**
  - H1 运行历史清理：DELETE /api/runs/{id} 单条删除 + POST /api/runs/cleanup 批量清理（保留最近 N 条策略，二次确认 + Toast 计数）+ MonitorPage 删除/清理入口
  - H2 API Key 使用审计：last_used_at/last_used_source 落库 + ApiKeysPage 最近使用列（按最近使用排序）
  - H3 数据源健康持久化：last_tested_at/last_test_ok 落库 + 列表健康徽标（灰/绿/红三态 + 异常汇总条）
  - H4 快捷键速查面板：? 键 / 标题栏按钮唤起 19 项速查面板（与代码实现一一对应）
  - H5 分享链接管理：GET /api/shares 全部活跃分享一览 + DELETE /api/shares/{flow_id} 一键撤销 + SharesDialog 弹窗（剩余天数倒计时，撤销后原链 404）
- **Run18 前后端健壮性（I1-I5 + R3）**
  - I1 SSE 实时通道：/api/events 长连接推送运行/通知事件，替换 30s 轮询（运行结束、通知红点即时刷新，指数退避重连）
  - I2 前端请求层健壮性：api() 默认 15s 超时（timeoutMs 可覆盖）+ 调用方 AbortSignal 可取消 + GET 幂等请求失败重试 1 次（指数退避 500ms，非 GET 不重试）+ 统一网络错误提示（超时/断网/5xx/4xx 友好中文）
  - I3 Webhook 投递保障：失败指数退避重试（1s/5s/30s×3）+ webhook_deliveries 投递日志（每次尝试落一条）+ deliveries 列表端点（最近 20 条，归属隔离）+ 全败写 run_failed 站内通知（1h 去重）
  - I4 运行结果导出：GET /api/runs/{id}/export CSV/JSON（CSV utf-8-sig BOM 中文原样）+ 详情抽屉导出按钮（复用结果快照）
  - I5 开放端口流式输出：stream=1 chunked 响应 + MAX_STREAM_ROWS 截断（meta total/truncated/truncated_at，stream×page 400 互斥，roadmap P1 #8 务实版）
  - R3 前后端契约审计：types.ts 类型漂移修复 + client.ts 方法返回类型化 + 审查文档 docs/audit-run18-contract.md
- **Run18.5 数据安全 × 发行成熟度 × 运行治理（J1-J4 / K1-K3 / L1-L5 / M1-M4）**
  - J1 全量备份/恢复：POST /api/backup/export（可见流程含版本历史/数据源/定时任务/用户偏好，密码仅 Fernet 密文绝不落明文）+ POST /api/backup/import（dry_run 预览不落库 → 正式导入 old→new ID 重映射 + 名称冲突 error=409/overwrite=覆盖 + 逐条校验 422 + 审计落库）+ 设置页「数据备份」页签（导出下载/选文件预览/确认恢复）
  - J2 桌面端更新体验：发现新版本弹窗（新版本号/更新说明摘要）+ 一键前往下载（自动更新务实版，Web 降级 window.open）
  - J3 官网补全：下载区 + 桌面端快速上手 + 更新日志入口 + FAQ 增至 7 条
  - J4 监控运行趋势图：/api/stats/trend 按天聚合 + SVG 迷你柱状图（近 7/30 天切换）
  - K1 流程列表批量管理：名称搜索 + 多选批量删除/导出 DSL
  - K2 AI 运行错误分析：试运行失败一键归因 + 修复建议
  - K3 定时任务增强：复制调度 + 多选批量启停/删除
  - L1 Webhook 投递签名校验：HMAC-SHA256 + 共享密钥轮换 + 时间戳防重放
  - L2 运行取消/停止：POST /api/runs/{id}/cancel + MonitorPage 取消入口
  - L3 定时任务上次运行反馈：last_run_at/last_status 落调度列表 + 状态徽标
  - L4 Webhook 触发限流：per-token 60/min + 429/Retry-After
  - L5 运行历史一键重跑：POST /api/runs/{id}/rerun 复用参数快照 + RunDetailDrawer 重跑按钮
  - M1 全站时间戳时区修复：naive UTC 补 Z 解析，列表/运行/审计时间消除 8 小时偏差
  - M2 Webhook 测试触发：WebhookDialog 内置测试入口（currentParams 画布参数快照）+ 触发响应带 run_id 直达调用记录
  - M3 流程图导出图片：SVG（无 script）/PNG（2 倍尺寸）导出 + 大流程确认框（提交信息误标为 M2，内容与回归均正确）
  - M4 节点级输出落库：node_outputs 从仅 debug 扩展至 schedule/webhook/open 全路径（大结果截断/失败节点定位/老数据降级）
- **画布体验与交互（AFFiNE 借鉴批 11 卡）**
  - H1 全局 ⌘K 命令面板：搜索节点/跳转页面/执行命令一体（f5052b4）
  - H2 节点类型就地转换：选中按「/」斜杠菜单 + 右键「转换为…」（5c9de0a）
  - H3 节点/便签 hover 快捷操作条：就近操作免右键（e39eed1）
  - H4 画布体验小件批：首次操作提示 + 空格平移 + 缩放自动收起 + 背景三档（b13b041）
  - H5 亮/暗主题三档 + 设置页左分组导航：令牌级切换（6eff631）
  - H6 软删除 + 回收站：deleted_at 迁移 / DELETE 软删 / trash+restore+permanent 端点 / 回收站视图（bc2b56b）
  - M1 列表行信息密度：双时间戳 + 首段摘要 + naive UTC 解析修复（f873abb）
  - M4 便签增强：标题条常驻折叠 + 宽度可配 + zoom 字号升档（963487a）
  - M5 图标化：便签 emoji 图标 + 节点库条目图标（2dc7b74）
  - M7 空态引导规范：模板徽章行/表达式提示/bare 空行补 action + archived 过滤修复（ffc8bb5）
  - M13 保存时机反馈：「保存中…」瞬态徽章 +「已保存 HH:MM」流转（ad64a7f）
- **工程收口（Run18.19 十卡）**
  - U1 审计日志保留清理：audit_retention_days（默认 90）+ scheduler tick 惰性清理 + 自审计防刷（97640d7）
  - U2 同流程并发运行互斥：flow_run_lock 六入口统一接入（409/429/跳周期）（e32ad4f）
  - B5 子流程节点落地：DSL/递归执行/防环双防线/subflow-exclude 黑名单/属性面板适配（9507f79）
  - W1 数据源页浏览表结构：卡片浏览按钮 + 弹窗表/列结构 + 表名列名一键复制 + 失败态（e4f89bf）
  - W2 用户最后登录时间：User.last_login_at 存量库补列 + 登录打点 + UsersPage「最后登录」列（f31f723）
  - W3 测试用例结果持久化：last_pass/last_run_at 落库 + TestCasesDialog「上次结果」徽标（028ecd8）
  - W4 画布节点锁定：右键锁定/解锁（config.locked 持久化，locked 不入 undo 历史 + 框选删除/复制跳过）（7e72bfb）
  - X1 失败运行一键重跑：POST /runs/{id}/rerun 版本快照复现 + MonitorPage 行内重跑按钮（e613ce2）
  - X2 发布历史 + 一键回滚：POST /rollback/{version} 回滚并发布 vN+1 + FlowsPage「版本历史」入口（fa8a709）
  - R3 遗留清理批：dsl.py NodeType Literal 去重（16 成员单一列表）+ FlowsPage FlowItem 复用 Flow(Omit owner_id) + MeInfo 补 is_active（1671d74）

### Changed

- 版本号 1.1.0 → 1.2.0（Run17.5/18/18.5 功能批次，语义化 MINOR 递增）；单一来源 backend `APP_VERSION`，
  同步 pyproject / frontend·desktop package.json（含 lockfile）/ tauri.conf.json / Cargo.toml(+lock) /
  test_meta / e2e 断言（O1 版本专项 / INTEG 综合 / J2 更新体验）
- README 状态行版本 v0.1.0 → v1.2.0（S1 卡 t_d6a8d985 的功能矩阵补齐在其分支上，随后续合并落地；
  本卡仅修正版本号引用，矩阵未重写）
- 官网「当前版本」展示（website/index.html）v1.1.0 → v1.2.0；更新源 update.json 待 v1.2.0 实际打包
  发布（tag + Release）时同步

### Fixed

- M1 全站时间戳时区修复：naive UTC 补 Z 解析，列表/运行/审计时间消除 8 小时偏差（597c820，随 Run18.5 批并入）
- R3 前后端契约审计（Run18）：types.ts 类型漂移修复 + client.ts 方法返回类型化 + 审查文档
  docs/audit-run18-contract.md（f765f97，随 Run18 批并入）

---

## [1.1.0] — 对应 Run17 批次（画板细节 × 数据治理 × 发行成熟度）

> 本版本对应 Run17 迭代批次（画板细节 × 数据治理 × 发行成熟度），
> 功能明细见 docs/轨迹日志.md 的 Run 17 轮次记录。回归全绿
> （492 pytest + 11 个 Playwright 冒烟脚本 297 断言 0 JS error + tsc/vite build）后定档发布。

### Added

- **画板工程**
  - F1 发布前体检面板：试运行/发布前静态校验（孤立节点/缺参/未连线），错误/警告分级 +
    「未发现问题 ✓」态 + 便签节点豁免 + validate/excel/window 必填检查
  - F2 节点搜索定位：Ctrl/Cmd+F 按名称/类型/数据源过滤，↑↓ 选择 + Enter 居中高亮
  - F3 编辑防抖自动保存：dirty 后 9s 静默落库，失败 toast 保持 dirty 并 10s 重试
- **数据治理**
  - F4 数据源标签：tags 字段（存量库自动补列）+ 列表 chips/筛选条 + 编辑弹窗 chip 输入 +
    画布下拉标签展示
  - F5 跨库 JOIN 识别：引擎跨源 join 测试固化（冲突列命名规则断言 + 二次冲突 _2 序号防覆盖）+
    join 面板跨库提示条/弱提示
- **运维与发行**
  - F6 监控时间范围：stats days 白名单（1/7/14/30/90）+ 监控页近 7/30 天/自定义切换
  - F7 站内通知中心：失败/Key 预警事件站内留痕 + 顶栏铃铛红点 + 抽屉列表跳转
  - F8 工作台首页：登录默认落地 /dashboard（统计卡/最近运行/最近流程/健康提示/快捷新建）
  - F9 流程星标收藏：starred 字段 + PATCH /star 路由（越权 403）+ 列表置顶排序

### Changed

- 版本号 1.0.0 → 1.1.0（Run17 功能批次，语义化 MINOR 递增）；单一来源 backend `APP_VERSION`，
  同步 pyproject / frontend·desktop package.json（含 lockfile）/ tauri.conf.json / Cargo.toml(+lock) /
  test_meta / e2e 断言（顺带对齐 desktop package-lock.json 残留的 0.2.0）

### Fixed

- R1 代码一致性复查问题清单（6 处 P1）逐项修复
- R2 UI 一致性复查：P0 页面级 fixed 遮罩被层叠上下文困在顶栏之下（运行详情抽屉 ✕ 被顶栏截获）、
  P1 弹窗页脚统一 .btn-dialog 体系（关于/AI 生成）、Run16 新 UI 硬编码色值令牌化
- 8 个 e2e 脚本登录落点适配 F8 工作台（先等 /dashboard 再直达 /flows）；6 个脚本 BASE 端口统一 5173；
  flows.py debug_run 日志 row_count 补调用（R1 重构遗留，仅日志）

---

## [1.0.0] — 首个正式发行版（Run16 存档点）

> 首发版本：Run16 大合并（25 分支整合）后的存档点，回归全绿
> （460 pytest + 29 项 INTEG 综合冒烟 + tsc/vite build + 0 JS error）后定档发布。
> 功能明细 = 0.1.0 功能底座（Run7–15）+ 0.2.0 批次（Run16），见 docs/轨迹日志.md 轮次记录。

### Added

- **首个正式发行版（milestone）**：从 0.x 迭代阶段转正为 1.0.0 稳定发行线，
  能力覆盖多用户权限 / SQL 浏览器 / 画布工程 / DSL 引擎 / 数据校验·窗口函数·缓存·AI 生成节点 /
  开放数据端口 / 定时任务 / 监控图表 / 设置页 / 运行详情 / API Key 预警 / 登录防护 / 错误边界 /
  桌面窗口记忆 / 官网与路线图（详见下方 0.1.0 / 0.2.0 各节）
- **发行链路首跑**：本地打包 macOS 安装包（DataSail.app + DMG）→ GitHub Release v1.0.0 发布，
  构建产物可打开评估；「检查更新」仍走 UPDATE_URL 静态目录链路（未配置返回 501，属预期）

### Changed

- 版本号 0.2.0 → 1.0.0（语义化 MAJOR 转正）；单一来源 backend `APP_VERSION`，
  同步 pyproject / frontend package.json / desktop package.json / tauri.conf.json / Cargo.toml
- 0.x 迭代阶段收官，此后功能批次按 MINOR 递增（1.1.0 …），缺陷修复按 PATCH 递增

### Fixed

- （承继 0.2.0 节 Fixed：R1/R2 审计门禁问题清单逐项修复后随首发一并发布）

---

## [0.2.0] — 对应 Run16 批次

> 本版本对应 Run16 迭代批次（数据库工程 × 画板工程 × 发行成熟度），
> 功能明细见 docs/轨迹日志.md 的 Run 16 轮次记录。

### Added

- **引擎能力**
  - E1 数据校验节点：规则配置 + 校验报告 / 异常行两种输出模式（引擎 + 画布）
  - E2 窗口函数节点：row_number / rank / lag 分区排序（引擎）
  - E3 节点级结果缓存：SQL 节点 TTL 缓存 + 命中标记（引擎）
  - E4 AI 辅助生成流程：自然语言 → DSL 预览上画布（AI 旗舰能力）
  - W1 引擎护栏：SQL 执行超时 + 行数上限截断
- **画板体验**
  - C6 transform 表达式增强：字段选择器 + 函数提示
  - C7 试运行参数预设：命名保存、一键重跑
  - C8 节点右键菜单：复制 / 删除 / 断开连线
  - C9 便签节点：画布注释，不进引擎
  - W8 试运行样例数据模式：无库跑通流程（mock 数据）
- **设定与运维**
  - S1 设置页：个人资料 / 修改密码 / 偏好
  - S2 运行详情抽屉：单次调用请求 / 响应 / 耗时
  - S3 API Key 到期预警：7 天内标黄 + 顶部提示条
  - O1 版本信息与更新检查：`/api/meta` 版本接口 + 关于弹窗 + 「检查更新」（不依赖 GitHub CI）
  - W9 登录暴力破解防护：失败限速 + 审计留痕
  - W10 前端错误边界：组件崩溃不白屏
  - W11 后端日志落盘 + 轮转
  - W5 运行历史导出 CSV
  - W4 桌面端窗口状态记忆：尺寸 / 位置跨启动恢复
- **发行成熟度**
  - W2 CHANGELOG + 版本发布规范（本文件与 docs/versioning.md）
  - W3 LICENSE + README 发行化（对外文档基本盘）
  - W7 分诊文档治理：勾除已完成项、标注去处
  - W12 示例流程校验跑通 + 用法说明
  - O2 官网落地页 + 路线图文档（未来展望归宿）

### Changed

- 版本号统一为单一来源：后端 `APP_VERSION = "0.2.0"`，前端 / 桌面端版本展示改为从 `/api/meta` 读取，不再三处散落硬编码

### Fixed

- R1/R2 审计门禁（代码一致性复查、UI 一致性复查）产出的问题清单逐项修复

---

## [0.1.0] — 对应 Run7–15 既有功能集合

> 首个可发布版本：从零搭建到「当作正式发行软件」的完整功能底座，
> 对应迭代轨迹日志 Run 7–15（破土 → 多用户监控 → 画布体验 → 引擎能力 → 文件通知 → 开放端口 → 全面审计）。

### Added

- **核心平台（Run 7–9 破土）**
  - FastAPI 后端：SQLAlchemy + SQLite 元数据库 + Fernet 加密数据源密码
  - React Flow 画布前端 + DSL 引擎（nodes+edges → 拓扑排序逐节点执行，统一数据帧 records+schema）
  - 开放数据端口 `/api/open/{flow_id}/{version}`：独立版本号、URL 永不变化
  - 开放端口增强：GET 调用（query 参数自动转类型）、分页（total/page/page_size）、CSV 导出（Accept/format）
  - 运行历史：open/debug/schedule 全来源记录 + 编辑器「调用记录」弹窗 + 级联清理
  - 定时任务：cron 周期执行已发布流程（Celery beat 30s 心跳 + 立即运行 + 暂停/恢复 + 占位符参数 + 管理页）
- **多用户与监控（Run 10）**
  - 用户管理：管理员创建用户 / 重置密码 / 禁用 / 角色，防自锁
  - 资源归属隔离：数据源 / 流程 / API Key / 定时任务 / 运行历史 / 统计按 owner 隔离，越权统一 404
  - 运行监控图表：统计 API（按天运行量 / 成功率 / 平均耗时，近 7/30 天）+「监控」页（CSS 自绘图表、30s 自动刷新）
- **画布体验（Run 11–12）**
  - 编辑体验大改 12 条：Office/WPS 风格功能区、沉浸式编辑、撤销/重做（60 步历史）、触控板手势平移缩放、小地图点击跳转、字段字典（字段名→中文备注三处可见）、备注弹出编辑、参数 tooltip、节点计数浮标
  - 画布体验大改 12 项：新建流程自动带「开始」节点 + 空 DSL 创建、模板创建 + 空画布引导、复制端口死链修复、长流程 fitView 最小缩放 + 视口记忆、节点卡片显示名（不泄漏内部 ID）、试运行中间输出定位、浮点噪声格式化、节点右键菜单、隐藏水印 + 中文缩放控件 + 小地图按类型着色、运行前自动保存
  - 分层自动布局：真实 19 节点链零重叠 / 折行 / 高低混排 / 幂等
- **引擎能力（Run 12–13）**
  - 节点类型：start / sql_source / http_source / csv_source / join / transform（map/filter/aggregate/dedup/compute/sort/limit）/ branch / constant / union / script / output
  - HTTP 请求节点（URL/请求头/请求体 `{{参数}}` 模板、JSON 自动转数据帧、data_path 提取）
  - CSV 数据源节点（粘贴即用、分隔符/表头配置、数值自动识别）
  - Excel 数据源节点（文件数据源）
  - 图表节点：引擎侧聚合 + ECharts 渲染 + format=chart
  - SQL 编写体验：表结构浏览器 + SELECT 模板 + 语法高亮
  - 子流程、通知推送（企微 / 邮件 / Webhook）
  - 分诊 P1/P2 十二项：测试用例集、试运行着色、CSV 输出下载、多输出端、定时任务跳转、Webhook 等
- **开放端口与文档（Run 14）**
  - OpenAPI 文档自动生成 + 在线调试台
  - 运行结果对比 diff、审计日志
  - 试运行结果面板：截断提示 + 单元格悬浮全文 + 导出 CSV/JSON
- **UI 一致性与流程管理（Run 13–15）**
  - 流程模板库：场景模板 10+5 套合一 + TemplatePickerModal
  - 流程导入 / 导出 + 只读分享链接
  - 版本历史：DSL diff 对比 + 旧 DSL 预览 + 一键回滚
  - 跨流程粘贴、节点分组 + 批量操作
  - 全站统一 Toast / Skeleton / EmptyState、快捷键面板、缩放百分比、连线标签、最近使用排序、定时任务跳转趋势
- **安全设计**
  - SQL 只读校验（sqlparse：只允许单条 SELECT，拦截 DDL/DML/多语句/危险函数，保存与执行双重校验）
  - JWT 登录（禁用账号登录/旧 token 立即失效）、多用户隔离
  - API Key 独立体系：绑定流程作用域、过期时间、每分钟限流（Redis 计数，无 Redis 降级内存）
  - 表达式沙箱：AST 白名单求值，禁止属性访问/任意调用

### Fixed

- P0/P1 主路径硬伤：新建流程必 422、复制端口死链、长流程蚂蚁字、卡片泄漏内部 ID（Run 12 修复）
- 引擎 file_provider 注入缺失：webhook / 定时 / open / 回归全部运行入口统一注入（Run 13）
- 监控页 E2E 冒烟时序与增量断言（Run 10）

### Changed

- UI 一致性从「各写各的」走向「一套组件语言」：统一 Toast/Skeleton/EmptyState 与控件库（Run 15）
- 三层验收基线确立：pytest + tsc/vite build + Playwright 无头冒烟（0 JS error）
