---
id: acceptance
title: 验收总则模版
category: rail-spec
tags: [rail-spec, 轨道文本, 验收, kanban, 测试]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 用途

写进 `docs/iterations/<feature>/01-轨道文本.md` 第 5 节，所有子卡的验收底线，卡 body 只写增量断言。

## 模版

```markdown
## 5. 验收总则

| 维度 | 标准 |
|------|------|
| 后端测试 | pytest backend/tests -x 全绿；新增功能必须带用例 |
| 前端构建 | npm run build 通过，tsc 零错误 |
| 冒烟 | 核心链路 curl/Playwright 冒烟脚本通过 |
| 类型 | 不引入 any 断言逃逸；schema 变更同步 types.ts |
| 文档 | API 变更同步 DocsPage 对应小节 |

执行卡验收 = 总则 + 卡内【验收】小节的增量断言。
INTEG 验收 = 全量总则重跑（合并后 main 上）。
```

## 要点

1. 验收标准必须**可测**——「页面正常」不合格，「curl /api/v1/x 返回 code=0」合格。
2. worker 自测自证：跑完把命令+结果贴在卡 comment 再 complete。
3. 禁止跳过失败用例合入（skip/xfail 滥用 = INTEG 打回）。
