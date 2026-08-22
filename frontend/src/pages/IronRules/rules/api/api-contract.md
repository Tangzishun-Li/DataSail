---
id: api-contract
title: REST API 契约铁律
category: api
tags: [api, rest, contract, 接口, 契约, 字段冻结]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 总则

- 所有接口统一挂在 `/api/v1` 前缀下；破坏性变更必须升版本（`/api/v2`），禁止原地改语义。
- 路径用**名词复数**，不用动词：`GET /forms`、`POST /forms`、`GET /forms/{id}`、`DELETE /forms/{id}`。
- 方法语义冻结：GET 幂等只读；PUT 全量替换；PATCH 局部更新；DELETE 幂等删除。
- 字段命名一经发布即**冻结**——改名 = 破坏性变更，只能新增字段 + 旧字段标记 deprecated。

## 请求约定

- 分页统一 `page`（1 起）+ `page_size`（默认 20，上限 100），响应带 `total`。
- 时间一律 ISO8601 UTC（`2026-08-22T08:00:00Z`），禁止本地时区字符串裸奔。
- ID 一律字符串或整数二选一，全库一致；禁止同一资源在不同接口类型漂移。

## 响应约定

统一信封结构：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {}
}
```

- `code=0` 表示成功，非 0 见错误码铁律（`iron search error-code`）。
- 列表响应 `data` 必须是 `{ "items": [], "total": 0 }`，不要裸数组。

## 字段冻结流程

新增字段先在契约文档登记，前后端并行实现：

```yaml
# 契约冻结节（写进 docs/iterations/<feature>/01-轨道文本.md）
FormSummary:
  id: int                 # 冻结
  title: str              # 冻结
  response_count: int     # R65 新增，只增不改
```

## 调用示例

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/api/v1/forms?page=1&page_size=20
```
