---
id: versioning
title: 接口版本与变更管理铁律
category: api
tags: [api, versioning, 版本, 变更, deprecated]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 版本策略

- URL 路径版本：`/api/v1/...`；破坏性变更开 `/api/v2/...`，v1 保留一个过渡期（≥ 30 天）。
- **非破坏性变更不升版本**，原地追加：
  - 响应加新字段（老客户端忽略未知字段）
  - 加新端点
  - 加可选请求参数
- **破坏性变更清单**（必须升版本或走废弃流程）：
  - 删字段/改字段名
  - 改字段类型（int→string）
  - 改必填性（可选→必填）
  - 改错误码语义
  - 改 URL 路径或方法

## 废弃流程

```
1. 响应头标记：Deprecation: true + Sunset: <日期>
2. 文档标记：DocsPage 该端点标「deprecated，将于 X 日下线」
3. 日志观测：旧端点调用量归零后才物理删除
4. 物理删除前在 CHANGELOG 记录迁移指引
```

```python
# FastAPI 示例
@app.get("/api/v1/legacy-search", deprecated=True)
def legacy_search():
    ...  # Sunset: 2026-10-01
```

## 内部模块版本

前端调后端统一走 `frontend/src/api/client.ts` 单出口；后端 schema 变更必须同步 `frontend/src/types.ts`，两边同卡同提交，禁止只改一边。

## CHANGELOG 纪律

用户可见的变更（新功能/修复/破坏性变更）必须记 CHANGELOG.md，格式 `[类型] 描述 (Run/卡号)`。
