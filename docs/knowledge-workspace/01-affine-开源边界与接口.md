# 01 · AFFiNE 开源边界与接口

> 创建时间：2026-08-13  
> 更新时间：2026-08-13  
> 取证：AFFiNE 官方 about-us / EE LICENSE、Mintlify API Overview、GitHub Discussion #6052、OctoBase README；对照本机 AFFiNE v0.27.3 与 `affine-ref/`。

## 1. 许可分层（半开源的具体含义）

AFFiNE 不是「全开源可商用再分发」，而是分层：

### 1.1 可自由用的部分

- **BlockSuite**（块编辑器 / edgeless 画布）：MIT，适合作为「编辑器引擎」研究或嵌入。
- **桌面壳与大部分前端**：官方称 MIT；客户端编译产物中的 JS/CSS 按 MPL 2.0 说明处理。
- **本机 local-first 工作区**：数据在本机，不经过 Cloud 也能用文档和画布。

### 1.2 源码可见、生产受限的部分

`packages/backend/server` 使用 **AFFiNE Enterprise Edition License**：

- 可阅读、可为本机开发/测试改代码。
- **生产使用**须符合 [AFFiNE Subscription Terms](https://affine.pro/terms/#subscription)，并具备对应席位的 EE 订阅。
- 官方 about-us（2026）：无商业协议时，后端以审阅为主；修改、编译、再分发需授权。
- 自托管 Team 档约 $10/席/月（10+ 席），含优先支持。这不是「免费自建后端当自己的 SaaS」。

### 1.3 传染性开源

- **OctoBase**（协作/CRDT 数据引擎）：AGPL-3.0。嵌入到 DataSail 服务端会把对应代码置于 AGPL 义务下。仓库仍写「未生产就绪」。
- 结论：DataSail **不要**把 OctoBase 当默认存储。

### 1.4 对「联动」的直接推论

| 做法 | 是否建议 | 原因 |
| --- | --- | --- |
| 学交互、学信息架构 | 建议 | 已做一批，可继续 |
| 嵌入 BlockSuite 只当编辑器 | 谨慎建议 | MIT；快照必须写回 DataSail |
| 自托管完整 AFFiNE 当旁路阅读器 | 可选 | 注意 EE 生产条款 |
| 把 AFFiNE Cloud 当知识库 | 不建议 | 数据主权、配额、协议都在对方 |
| Fork EE 后端当 DataSail 知识服务 | 不建议 | 许可 + 体量 + Yjs 模型与 DSL 不合 |

## 2. 官方接口面（2026）

主协议是 **GraphQL**，不是 DataSail 这种 REST 资源树。

### 2.1 GraphQL

- 端点：`POST https://{host}/graphql`
- 开发机：`http://localhost:3010/graphql`（GraphiQL）
- 鉴权：`Authorization: Bearer <access_token>` 或 Session Cookie
- 客户端版本头：`x-affine-client-version`（要求 `>= 0.25.0`，过低会 `UNSUPPORTED_CLIENT_VERSION`）
- 限流：默认 120 次 / 60s；敏感操作 20 次 / 60s；超限 `429` / `TOO_MANY_REQUEST`

核心资源（官方 Overview）：

- Users / Workspaces / Documents
- Blobs（附件）
- Comments / Copilot / Notifications
- Subscriptions（计费，Cloud 向）

示例（只读当前用户）：

```graphql
query {
  currentUser { id email name }
}
```

工作区列表（鉴权探测用）：

```graphql
query {
  workspaces { id name public }
}
```

### 2.2 认证 REST

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/auth/sign-in` | 邮箱密码；也可只发 email 走 magic link |
| POST | `/api/auth/magic-link` | 邮箱一次性码换会话 |
| GET | `/api/auth/session` | 当前用户 |
| POST | `/api/auth/sign-out` | 登出（需 `x-affine-csrf-token`） |
| GET | `/api/oauth/authorize` | Google / GitHub / Apple / OIDC |

Cookie：`affine_session`（HttpOnly）、`affine_user_id`、`affine_csrf_token`。

Access Token：登录后 GraphQL `generateUserAccessToken`，形如 `affine_sk_…`，明文只出现一次。

### 2.3 文档快照 REST（协作内核）

源码与社区讨论指向：

```text
GET /api/workspaces/:workspaceId/docs/:docId/histories/:timestamp
```

返回 **Yjs update 二进制**（`arrayBuffer`），不是 Markdown。要读出标题/块，必须懂 AFFiNE 的 Y.Doc 结构（`getMap` / `getArray` / `getText`）。

### 2.4 实时同步

- Socket.IO 网关（`packages/backend/server/src/core/sync/gateway.ts`）
- 协议版本头（如 `sync-025` / `sync-026`），不兼容会无法同步
- 反代必须开 WebSocket，否则客户端停在 Syncing、REST 404
- 这是 CRDT 推送，不是 DataSail 的 `/api/events` SSE

### 2.5 本机已验证的产品表面（v0.27.3）

见 `affine-ref/README.md` 与四份分析卡。和 DataSail 可对位的是：

- 侧栏：All docs / Journals / Tags / Collections / Trash / Import / Template
- 右栏 tab：properties / outline / journal / frame / chat
- 页面 ↔ edgeless 双模式
- ⌘K、斜杠菜单、便签浮条

**不能对位、也不该学进 DataSail 内核的**：AI 全家桶、数据库块多视图、完整 split-view、Journals、嵌入同步文档。

## 3. 若做「联动」，只允许三种契约

### A. 只读桥（最低风险）

DataSail 用用户配置的 AFFiNE Access Token，拉 `workspaces` / 文档元数据，在知识页显示「外部文档」卡片。正文不进 DataSail 库，或只缓存标题与更新时间。

### B. 导出/导入（推荐的单向）

- DataSail 文档 → Markdown / `.md` + 附件 zip → 用户自行导入 AFFiNE
- AFFiNE → 用户导出 Markdown → DataSail `POST /api/knowledge/docs/import`
- 不维护实时双向同步，避免 Yjs ↔ Markdown 往返丢失

### C. 嵌入编辑器（中期）

在 DataSail 文档页嵌入 BlockSuite（MIT），`onSave` 把快照写成 DataSail 的 `body_md` 或 `body_json`。  
**不**连接 AFFiNE 同步网关。

禁止：把 DataSail JWT 换成 AFFiNE session、把 `flows.dsl` 当 Y.Doc、在生产编译 EE 后端当自己的同步服务（除非已买授权并接受体量）。

## 4. 接口对照（决策用）

| 能力 | AFFiNE | DataSail 现状 | 步进策略 |
| --- | --- | --- | --- |
| 工作区 | GraphQL `workspaces` | 无（全局扁平资源） | 自建 `workspaces` 轻量空间，或先用「收藏夹 + 标签」 |
| 文档 | Yjs 文档 + 历史二进制 | `DocsPage` 是内置产品手册，不是用户知识 | 自建 `knowledge_docs`（Markdown） |
| 附件 | Blobs + 配额 | `file_assets` 10MB BLOB，服务 CSV/Excel 节点 | 扩展 kind + 磁盘存储 |
| 实时协作 | Socket.IO + CRDT | SSE 只推运行/通知 | 先不做；冲突用 `updated_at` 乐观锁 |
| 回收站 | Trash 页 | 流程已有 `deleted_at` | 文档复用同一套软删 |
| 搜索 | 工作区全文（Cloud/自托管） | 流程名/标签/文件名 | 先 SQL LIKE，再 FTS5/pg_trgm |
| 鉴权 | Cookie / `affine_sk_` / OAuth | JWT + API Key（开放端口） | 知识 API 走现有 JWT，不新造一套 |
