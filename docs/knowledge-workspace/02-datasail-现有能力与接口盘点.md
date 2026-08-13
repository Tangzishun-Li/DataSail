# 02 · DataSail 现有能力与接口盘点

> 创建时间：2026-08-13  
> 更新时间：2026-08-13  
> 对照代码：`frontend/src/api/client.ts`、`backend/app/routers/*`、`backend/app/models/__init__.py`

## 1. 产品已经有的「知识相邻」能力

DataSail 不是空白：有些像知识库，有些只是数据工程附件。

| 能力 | 现状 | 距离 AFFiNE 文档 |
| --- | --- | --- |
| 流程 | 画布 DSL、版本、回收站、标签、星标、分享 | 这是「可运行的图」，不是文章 |
| 内置文档页 `/docs` | `DocsPage.tsx` 写死的产品手册 | **不是**用户知识库 |
| 文件资产 `/files` | CSV/Excel 上传、预览、引用、下载、孤儿清理 | 服务 `excel_source` / `csv_source`，10MB 入库 BLOB |
| 数据源 | 外库连接 + 脱敏 + 测试历史 | 查询引擎，不是笔记 |
| 备份 | `POST /api/backup/export|import` | 整站元数据，不含「一篇一篇的知识文档」 |
| 搜索 | 流程名/标签、文件名、⌘K 导航 | 无全文、无跨类型链接图 |

## 2. 现有 REST 地图（知识方案会复用的）

### 2.1 身份与主权

- `POST /api/auth/login` · `GET /api/auth/me` · 2FA / 会话
- 资源一律 `owner_id` 隔离；管理员看全量
- 开放端口另走 API Key，与知识库无关，保持隔离

### 2.2 流程（不要改语义）

`/api/flows`：CRUD、DSL、发布版本、回滚、软删/恢复/彻底删除、复制、导入导出、分享、字段提取、标签聚合。

知识方案只允许：**链接到 flow_id**，不把 DSL 搬进文档表。

### 2.3 文件（要扩展，不要推翻）

`/api/files`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/files` | 列表，keyword / sort / order |
| POST | `/api/files` | multipart 上传 |
| GET | `/api/files/{id}/preview` | 表预览（sheet / header / encoding） |
| GET | `/api/files/{id}/refs` | 被哪些流程引用 |
| PATCH | `/api/files/{id}` | 重命名（扩展名锁定） |
| POST | `/api/files/{id}/replace` | 同扩展名替换，id 不变 |
| DELETE | `/api/files/{id}` | 有引用默认 409，`force` 才删 |
| GET | `/api/files/{id}/download` | 鉴权下载 |
| POST | `/api/files/batch-download` | zip |
| GET | `/api/files/stats` | 数量 / 占用 / 无引用数 |
| POST | `/api/files/cleanup-orphans` | 清孤儿 |

表 `file_assets`：`filename, content(BLOB), content_type, size, sheet_names, owner_id`。  
上限 10MB、内容进库——适合表格源，**不适合** PDF/图片知识库。

### 2.4 数据源

`/api/datasources`：连接信息 Fernet 加密，`mask_fields` 只在输出层打码。  
知识文档可以「引用数据源」做说明，绝不能把密码写进 Markdown。

### 2.5 备份

`/api/backup/export` 已含可见流程、版本、数据源、偏好。  
知识表落地后必须扩进同一备份包，否则「自己的库」不完整。

## 3. 数据模型对照

```text
User
 ├─ DataSource          外库连接（密码密文）
 ├─ FileAsset           表格文件 BLOB（数据流用）
 ├─ Flow                DSL JSON + 版本 + 运行 + 调度
 │   ├─ FlowVersion
 │   ├─ FlowRun
 │   ├─ FlowSchedule
 │   └─ FlowTestCase
 └─ （缺）Workspace / KnowledgeDoc / KnowledgeLink / KnowledgeBlob
```

没有：文件夹树、文档正文、块级引用、`[[wiki]]` 链接、文档级回收站、全文索引。

## 4. 缺口清单（按价值）

1. **用户文档实体**：标题 + 正文 + 更新时间 + 软删。没有它，侧栏「所有文档」无从谈起。
2. **文档 ↔ 流程 / 数据源 / 文件** 的链接表。否则知识与数据流是两张皮。
3. **知识类文件**：PDF / Markdown / 图片走磁盘或对象存储，与 10MB BLOB 分流。
4. **工作区或文件夹**：流程多了靠标签；文档多了必须有树。
5. **搜索**：先标题/正文 LIKE，再 FTS。
6. **导入导出**：`.md` / zip，与 AFFiNE 单向互通（见 01）。

## 5. 明确不复用的现成页

- `DocsPage`：继续当产品手册，路由 `/docs` 不动。用户知识走新路由，例如 `/knowledge`。
- `FilesPage`：继续当「数据文件资产」。知识附件可同页加筛选项，或 `/knowledge/files` 分视图，避免把 Excel 源和说明书混成一张无差别表。
