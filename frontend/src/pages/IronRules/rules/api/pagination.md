---
id: pagination
title: 分页约定铁律
category: api
tags: [api, 分页, pagination, list, page]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 参数约定

| 参数 | 类型 | 默认 | 上限 |
|------|------|------|------|
| page | int ≥ 1 | 1 | — |
| page_size | int | 20 | **100（服务端强制 clamp）** |
| sort_by | string | created_at | 白名单校验 |
| order | asc/desc | desc | — |

```text
GET /api/v1/forms?page=2&page_size=20&sort_by=updated_at&order=desc
```

## 响应结构

列表一律包信封，`data` 内固定形状：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {
    "items": [],
    "total": 137,
    "page": 2,
    "page_size": 20
  }
}
```

- `total` 必须返回真实总数（前端算页码用）；性能敏感场景才允许降级为 `has_more: true` 并在契约里注明。
- **禁止裸数组响应**——没有 total 的列表是契约事故。

## 实现要点

```python
page = max(1, page)
size = min(max(1, page_size), MAX_PAGE_SIZE)   # clamp，防一次拉全表
items = q.offset((page - 1) * size).limit(size).all()
```

大偏移量（page 很深）性能差时用游标分页：`?cursor=<last_id>&limit=20`，响应带 `next_cursor`。同一资源族只能选一种分页方式，不许混用。

## 导出例外

CSV/Excel 导出不算分页接口：单独端点、异步任务、文件下载，不受 page_size 上限约束但必须有行数上限告警。
