---
id: api-freeze
title: API 契约冻结节模版
category: rail-spec
tags: [rail-spec, 轨道文本, api, 契约, 冻结, 前后端并行]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 用途

前后端/多卡并行时把接口形状**字段级冻结**在轨道文本里，双方照表实现不打架。写进 `docs/iterations/<feature>/01-轨道文本.md` 第 4 节。

## 模版

```markdown
## 4. API 契约（字段级冻结）

### POST /api/v1/forms/{id}/responses

请求体：
| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| answers | object | 是 | 题目ID→答案映射 |
| submitted_by | string | 否 | 填写人（匿名可空） |

响应 data：
| 字段 | 类型 | 说明 |
|------|------|------|
| response_id | int | 回复ID |
| created_at | str | ISO8601 UTC |

错误码：1002 缺参 / 4001 表单已关闭

冻结规则：
- 字段只增不改；改名/改类型 = 破坏性变更，必须升版本
- 实现方发现契约缺口 → 先改轨道文本登记 → 再写代码
```

## 要点

1. 冻结的是**形状**（字段名/类型/必填性），不是实现。
2. 契约修订权归父卡+INTEG；执行卡发现缺口只能提 comment，不能私自改表。
3. mock 先行：前端可按契约表先 mock 开发，后端按契约表实现，最后 INTEG 对齐。
