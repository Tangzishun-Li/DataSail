---
id: database
title: 数据库命名与建模规范
category: naming
tags: [naming, 命名, 数据库, sql, schema, 建模]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 命名

| 对象 | 规则 | 示例 |
|------|------|------|
| 表名 | 复数 snake_case | `forms`, `form_responses` |
| 列名 | snake_case | `created_at`, `owner_id` |
| 主键 | `id`（自增或 UUID） | `id INTEGER PRIMARY KEY` |
| 外键 | `<单数表名>_id` | `form_id`, `user_id` |
| 索引 | `ix_<表>_<列>` | `ix_forms_owner_id` |
| 布尔列 | `is_/has_` 前缀 | `is_active`, `has_attachment` |
| 时间列 | `_at` 后缀，UTC | `created_at`, `deleted_at` |
| 金额 | 整数分存储 | `amount_cents` |

## 建模硬规则

- 每表必备：`id` + `created_at`；软删除的表加 `deleted_at`（不用 is_deleted，保留时间可追溯）。
- 状态列用受控字符串而非魔法数字：`status TEXT CHECK(status IN ('draft','published','closed'))`。
- 枚举值变更 = 迁移，不是 UPDATE 数据——先改 CHECK/迁移脚本再改数据。
- JSON 列只存**展示性**结构（如快照），查询条件字段必须提升为真列。

## 迁移纪律

```bash
# 结构变更走迁移脚本，禁止手改生产库
alembic revision --autogenerate -m "add form_trash"
alembic upgrade head
```

- 迁移只增不改：已应用的迁移文件禁止编辑。
- 破坏性操作（删列/删表）先备份再迁移，迁移内写 down 路径。

## 查询规范

- 一律参数化（见注入铁律）；列表查询必带 LIMIT。
- 新增高频查询先看 EXPLAIN QUERY PLAN，全表扫描要加索引。
