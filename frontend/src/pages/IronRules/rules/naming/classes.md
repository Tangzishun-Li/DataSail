---
id: classes
title: 类与类型命名规范
category: naming
tags: [naming, 命名, 类, 类型, interface, schema]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## Python 类

| 场景 | 风格 | 示例 |
|------|------|------|
| SQLAlchemy 模型 | 单数 PascalCase | `class Form`, `class FormResponse` |
| Pydantic Schema | 用途后缀 | `FormCreate` / `FormUpdate` / `FormOut` / `FormDetail` |
| 异常 | Error 结尾 | `BizError`, `AuthError` |
| 服务类 | Service 结尾 | `FormService`（能用函数就不用类） |
| 枚举 | PascalCase + StrEnum | `class FormStatus(StrEnum)` |

```python
class FormStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
```

## TypeScript 类型

| 场景 | 风格 | 示例 |
|------|------|------|
| 数据形状 | interface + PascalCase | `interface FormSummary {}` |
| 联合类型 | Type 结尾 | `type ThemeMode = 'dark' \| 'light' \| 'auto'` |
| Props | Props 后缀 | `interface IronRulesPageProps {}` |
| API 响应 | 与后端 Schema 同名同形 | `FormOut` ↔ `FormOut` |
| 组件 | PascalCase，与文件名一致 | `IronRulesPage.tsx` |

## 同形契约

前后端共享的字段结构**同名同形**（后端 snake_case 直传）：后端 `FormOut.response_count` ↔ 前端 `FormSummary.response_count`。前端不做 camelCase 转换层——转换层是字段漂移的温床。

## 命名禁忌

- 禁 `Manager`/`Helper`/`Utils` 类名（垃圾抽屉，职责不清）。
- 禁 `Data`/`Info`/`Obj` 等无信息量词。
- 类型名与值名不冲突：`const Form = ...` + `interface Form` 共存是 TS 陷阱。
