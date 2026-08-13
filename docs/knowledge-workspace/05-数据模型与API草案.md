# 05 · 数据模型与 API 草案

> 创建时间：2026-08-13  
> 更新时间：2026-08-13  
> 状态：草案。实施时以本文件为合同，字段可增不可随便改语义。

## 1. 表

### 1.1 `workspaces`（P2 才建；P0 可用 `workspace_id=1` 隐式默认）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | |
| name | varchar(128) | |
| owner_id | int FK users | 与现有资源一致 |
| created_at / updated_at | datetime | |

### 1.2 `knowledge_docs`（P0）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | |
| workspace_id | int | P0 固定 1 |
| parent_id | int NULL | 文件夹/父文档，P2 用 |
| title | varchar(256) | |
| body_md | text | 权威正文（Markdown） |
| body_json | json NULL | P3 富文本快照，可空 |
| tags | json | 字符串列表，同 Flow.tags |
| pinned | bool | 置顶 |
| deleted_at | datetime NULL | 软删，同 Flow |
| owner_id | int FK | |
| created_at / updated_at | datetime | 乐观锁用 updated_at |

索引：`(owner_id, deleted_at)`、`(workspace_id, parent_id)`。

### 1.3 `knowledge_doc_versions`（P3）

抄 `flow_versions`：`doc_id, version, body_md, note, created_at`。  
P0 不做。自动保存先只更新当前行。

### 1.4 `knowledge_links`（P1）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | |
| from_type | varchar(16) | `doc` / `flow` / `datasource` / `file` |
| from_id | int | |
| to_type | varchar(16) | 同上 |
| to_id | int | |
| label | varchar(64) | 可选：说明 / 依赖 / 产出 |
| owner_id | int | |
| created_at | datetime | |

唯一约束：`(from_type, from_id, to_type, to_id)`。  
删除文档时级联删以其为端点的链接。

### 1.5 `file_assets` 扩展（P1）

存量兼容：

| 新列 | 默认 | 说明 |
| --- | --- | --- |
| kind | `'data'` | `data` = 旧行为；`knowledge` = 知识附件 |
| storage_key | NULL | 相对路径或对象键；`data` 且 content 非空时可空 |
| sha256 | NULL | 知识文件去重/备份校验 |
| ref_doc_id | NULL | 主挂载文档（可选，正式引用仍看 links） |

`kind=knowledge` 时上传写入 `DATASAIL_KNOWLEDGE_DIR`（默认 `backend/var/knowledge/`），`content` 保持空字节或不再填充。  
`kind=data` 行为与今天完全相同。

## 2. REST 草案

前缀：`/api/knowledge`  
鉴权：现有 JWT。越权/不存在统一 **404**（与流程一致，不暴露 id）。

### 2.1 文档

```text
GET    /api/knowledge/docs?q=&tag=&trash=0|1&parent_id=
POST   /api/knowledge/docs          { title, body_md, parent_id?, tags? }
GET    /api/knowledge/docs/{id}
PUT    /api/knowledge/docs/{id}     { title?, body_md?, tags?, parent_id?, updated_at }
                                    # updated_at 不匹配 → 409 冲突
DELETE /api/knowledge/docs/{id}     软删
POST   /api/knowledge/docs/{id}/restore
DELETE /api/knowledge/docs/{id}/permanent
GET    /api/knowledge/docs/{id}/links
POST   /api/knowledge/docs/{id}/links   { to_type, to_id, label? }
DELETE /api/knowledge/links/{link_id}
```

### 2.2 搜索（P2）

```text
GET /api/knowledge/search?q=&types=doc,flow,file
→ { docs: [...], flows: [...], files: [...] }
```

P2 实现：SQL `LIKE`。P2.1 再上 SQLite FTS5 / Postgres `pg_trgm`。

### 2.3 知识文件

继续走 `/api/files`，查询加 `kind=knowledge`：

```text
GET  /api/files?kind=knowledge&keyword=
POST /api/files          # multipart，字段 kind=knowledge
GET  /api/files/{id}/download
GET  /api/files/{id}/refs   # 扩展：返回文档引用 + 流程引用
```

不要为知识文件再开一套上传协议。

### 2.4 AFFiNE 桥（P4，默认 501）

```text
GET  /api/knowledge/bridges/affine/status
     → { enabled, host?, reason? }
GET  /api/knowledge/bridges/affine/workspaces
POST /api/knowledge/docs/{id}/export.md    下载
```

未配置 Token 时 `enabled=false`，与 `/api/ai/status` 同一模式。

## 3. 乐观锁

`PUT` 必须带客户端读到的 `updated_at`。  
服务端比较，不一致返回 409 `{ detail, server_updated_at, server_body_md }`，前端提示「已被更新，覆盖 / 重新加载」。  
这比一上来上 CRDT 便宜两个数量级。

## 4. 备份包增量

现有 `datasail-backup` JSON 增加：

```json
{
  "knowledge_docs": [ { "id", "title", "body_md", "tags", "parent_id", "..." } ],
  "knowledge_links": [ { "from_type", "from_id", "to_type", "to_id" } ],
  "knowledge_files": [ { "id", "filename", "sha256", "rel_path" } ]
}
```

二进制放同级目录 `knowledge-blobs/{sha256}`，导入时按 sha 去重。

## 5. 前端路由（建议）

| 路由 | 页 | 说明 |
| --- | --- | --- |
| `/knowledge` | 列表 + 编辑 | 新页，顶栏 NAV 加「知识」 |
| `/knowledge/:id` | 同页选中 | HashRouter 深链 |
| `/docs` | 产品手册 | 不改 |
| `/files` | 数据文件 | 加 kind 筛选即可 |

NAV 已偏挤（见 AFFiNE 借鉴 M11）。「知识」进主导航，「用户/审计」继续管理员折叠。

## 6. 与开放端口的隔离

`/api/open/{flow_id}/{version}` **永不**返回知识文档。  
知识不是数据产品，不走 API Key、不限流在开放端口那一套。

## 7. 实施时的迁移

1. `db.py` `_MIGRATE_COLUMNS` 给 `file_assets` 加列（与现有列迁移同一套路）。
2. `create_all` 建新表（幂等）。
3. 无数据回填：存量文件 `kind='data'`。
4. 测试：owner 隔离、软删 404、409 冲突、备份往返、文件引用拦截。
