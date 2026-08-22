---
id: files
title: 文件与目录命名规范
category: naming
tags: [naming, 命名, 文件, 目录, 结构]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## DataSail 前端结构（现状即规范）

```
frontend/src/
├── pages/                    # 路由页，PascalCase.tsx：FormsPage.tsx
│   └── form/                 # 页面子模块目录，kebab-case 或单数域名词
├── components/               # 复用组件 PascalCase.tsx：ShareDialog.tsx
├── api/client.ts             # API 单出口 kebab-case.ts
├── lib/                      # 工具函数 kebab-case.ts：load-rules.ts
└── store/ (或 hooks)         # 状态/hooks：use-xxx.ts
```

## Python 后端结构

```
backend/app/
├── routers/forms.py          # 路由：资源名复数 snake_case.py
├── services/form_service.py  # 服务：<domain>_service.py
├── models/forms.py           # ORM 模型按域聚合
├── schemas/__init__.py       # Pydantic schema
└── tests/test_forms_api.py   # 测试：test_<域>_<点>.py 一一对应
```

## 规则

- 组件文件 = 组件名：`IronRulesPage.tsx` 内 `export default IronRulesPage`。
- 一个文件一个主实体；工具集（lib）例外但同文件只放同一主题。
- 测试文件与被测文件同名加 `.test.` / `test_` 前缀，放平级或 tests/ 目录。
- 文档中文命名允许（docs/ 下），代码文件一律英文。
- **禁止**：`new/`、`temp/`、`copy of x.tsx`、`final_v2.py`——临时产物不进 git。

## 新页面接线清单（每次加页必查）

```text
1. pages/XxxPage.tsx
2. App.tsx lazy import + Route
3. NAV 数组（App.tsx:233）加导航项
4. 命令面板 paletteNavItems 自动继承 NAV ✅
5. data-testid 与 aria-label 补齐
```
