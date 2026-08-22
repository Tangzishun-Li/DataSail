---
id: variables
title: 变量命名规范
category: naming
tags: [naming, 命名, 变量, python, typescript]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## Python

| 场景 | 风格 | 示例 |
|------|------|------|
| 变量/函数 | snake_case | `response_count` |
| 类 | PascalCase | `FormResponse` |
| 常量 | UPPER_SNAKE | `MAX_PAGE_SIZE = 100` |
| 私有成员 | 前下划线 | `_internal_cache` |

- 布尔用 `is_/has_/can_` 前缀：`is_active`, `has_permission`。
- 禁止单字母命名（循环索引 i/j/k 除外）。
- 缩写约定：`id` 不写 `Id`/`ID`（Python），`db` 不写 `database`。

## TypeScript

| 场景 | 风格 | 示例 |
|------|------|------|
| 变量/函数 | camelCase | `responseCount` |
| 类型/组件 | PascalCase | `FormResponseCard` |
| 常量 | UPPER_SNAKE | `MAX_PAGE_SIZE` |
| 文件（组件） | PascalCase.tsx | `IronRulesPage.tsx` |
| 文件（工具） | kebab-case.ts | `load-rules.ts` |

- 事件处理 `handleXxx`，回调 prop `onXxx`。
- API 返回类型与后端字段一致（snake_case 直传不转驼峰），接口层定义 `interface` 保持同形。

## SQL

表名复数 snake_case：`forms`, `form_responses`；时间列统一 `created_at` / `updated_at`。
