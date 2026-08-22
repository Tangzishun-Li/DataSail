---
id: commit-convention
title: Git 提交规范
category: git
tags: [git, commit, 提交, conventional-commits, 规范]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 格式（Conventional Commits）

```
<type>(<scope>): <subject>

[optional body]
```

## type 清单

| type | 用途 | 示例 |
|------|------|------|
| feat | 新功能 | `feat(forms): 回复导出 CSV` |
| fix | 修 bug | `fix(engine): join 节点空指针` |
| docs | 只改文档 | `docs: 补充 API 错误码表` |
| refactor | 重构（不改行为） | `refactor(auth): 抽取 token 校验中间件` |
| test | 只改测试 | `test(forms): 补分页边界用例` |
| chore | 构建/工具/杂务 | `chore: 升级 vite 5.4` |
| perf | 性能优化 | `perf(monitor): 运行历史分页加载` |

## 硬规则

- subject 用祈使句、不带句号、≤ 50 字符：`add` 而不是 `added` / `adds`。
- 一次 commit 只做一件事；feat 与 fix 不混提。
- 破坏性变更：subject 加 `!`（`feat!:`）并在 body 写 `BREAKING CHANGE:` 说明迁移方式。
- scope 用模块名（forms / engine / auth / monitor…），不确定就省略括号。

## 示例

```bash
git commit -m "feat(iron-rules): 铁律片段库页面（搜索/复制/分类）"
git commit -m "fix(engine): 窗口函数节点分页越界"
```
