---
id: branch-naming
title: 分支命名规范
category: git
tags: [git, branch, 分支, kanban, worktree]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 格式

```
<type>/<ticket>-<slug>
```

| type | 用途 | 示例 |
|------|------|------|
| feat | 功能 | `feat/t812-form-export` |
| fix | 修复 | `fix/t809-join-null-pointer` |
| data | 看板卡（kanban 自动） | `data/t_6dacb56b-p1-rules` |
| integ | 收口合并 | `integ/p1-iron-rules` |

## 硬规则

- 全小写 + 连字符 `-`；禁止点号结尾、中文、空格（git 分支名非法字符会导致 worktree 创建失败）。
- slug ≤ 30 字符，说清楚做什么：`form-export` 好，`update` 不好。
- 一卡一分支一 worktree：卡完成即 merge，分支保留到 INTEG 收口后清理。
- main 只接受 PR/INTEG 合并，禁止直接 push。

## 清理约定

```bash
# 已合并分支安全删除（先验证再删）
git branch --merged main | grep -v main
git branch -d <branch>          # -d 只删已合并，安全
```

worktree 先 `git worktree remove <path>` 再删分支，顺序反了会留死链接。
