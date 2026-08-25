# 调研笔记 — orgspace（2026-08-24）

来源：web_search 多租户 SaaS 权限模型 / GitHub org 角色模型（摘要内化进 00 文档）。

## 业界共识（采纳）
1. **角色挂成员关系行**而非用户全局字段——同一人跨组织角色各异（Clerk/WorkOS 四角色范式 owner/admin/member/viewer）；我们映射为 owner/admin/editor/viewer。
2. **邀请独立于成员**：pending ≠ member，令牌只存哈希，过期/撤销显式状态机。
3. **每张租户表带 org_id**，查询不过滤就是 bug；DB 层 UNIQUE(org,user) 防重复。
4. **权限检查集中一个函数**（我们的 can_access + org_role），两条路径必有漏。
5. GitHub 模型印证：org owner ≠ repo admin 自动继承需明确规则；base permission 思路 → 我们简化为「组织资源默认成员可见、写按角色」。

## 竞品对照速记
- Slack/Discord：workspace 边界 + 角色分层；邀请链接可预设身份。
- Notion/Airtable：workspace 内 member/guest 两级 + 页面级 sharing；改动历史按页面留痕（我们的 change_log 对齐此模式，但加「人话摘要」差异化）。
- GitHub：org → team → repo 三层权限；我们砍掉 team 层（中型项目红线，roadmap 备选）。

## 本项目落地差异
- SQLite 单库共享部署（非 RLS 数据库），org 过滤在 SQLAlchemy 查询层做；
- 存量数据零迁移语义：org_id NULL = 个人空间 = 现状不变；
- 多端 = 同一 API 不同表现层，X-Org-Id 头为上下文载体（自创，轻于 subdomain/path 租由路由）；
- Department 表单域部门树不并轨——它是 SSO 组织架构同步产物，与权限空间解耦。
