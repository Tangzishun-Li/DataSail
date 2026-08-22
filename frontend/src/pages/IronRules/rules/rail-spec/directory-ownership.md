---
id: directory-ownership
title: 目录所有权表模版
category: rail-spec
tags: [rail-spec, 轨道文本, 所有权, kanban, 多卡并行]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 用途

多卡并行开发时的防冲突核心：每张卡声明自己独占的文件清单，其他卡只读。写进 `docs/iterations/<feature>/01-轨道文本.md`。

## 模版

```markdown
## 3. 目录所有权表

| 路径 | 属主卡 | 权限 |
|------|--------|------|
| frontend/src/pages/IronRules/ | P1 执行卡 | 独占读写 |
| frontend/src/App.tsx（路由注册行） | P1-4 卡 | 仅追加路由行 |
| docs/iterations/<feature>/ | 元任务 | 文档维护 |

规则：
- 只写自己名下的文件；别人文件只读
- 共享文件（路由/入口）改动必须最小化（追加行级别）
- 冲突 = 事故：发现别人属主文件被自己需求波及时，先在卡评论协商再动
```

## 要点

1. **每文件唯一属主**——同一文件两个属主等于没有属主。
2. 共享文件（App.tsx、router、main.py 注册处）单独立项一张小卡统一接线，其他卡不动它。
3. INTEG 卡拥有所有文件的收口修改权，修完在对应卡 comment 注明。
4. 表格随 Phase 推进**只增不改**——新 Phase 开新行，不重写旧行。
