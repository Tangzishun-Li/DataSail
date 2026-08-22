---
id: injection
title: 注入防护铁律
category: security
tags: [security, sql, injection, 注入, xss, 参数化]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## SQL 注入

**一切外部输入进 SQL 必须参数化**，没有例外。字符串拼接 SQL 直接算事故。

```python
# 正确：参数化
db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
db.execute("SELECT * FROM forms WHERE title LIKE %s LIMIT %s", (f"%{kw}%", size))

# 禁止：拼接
db.execute(f"SELECT * FROM users WHERE id = {user_id}")
db.execute("SELECT * FROM users WHERE id = " + user_id)
```

动态表名 / 列名无法参数化时，走**白名单校验**：

```python
ALLOWED_SORT = {"created_at", "updated_at", "title"}
if sort_by not in ALLOWED_SORT:
    raise BizError(1002, "invalid sort field")
```

## XSS

- 前端默认框架转义（React/Vue 自动），**禁止** `dangerouslySetInnerHTML` / `v-html` 渲染未净化输入。
- 富文本必须过 DOMPurify 或等价白名单净化后再渲染。
- URL 跳转参数校验协议白名单（http/https），防 `javascript:` 注入。

## 命令注入

用户输入参与 shell 命令时用参数数组形式，禁止拼字符串：

```python
# 正确
subprocess.run(["ffmpeg", "-i", src, "-o", dst], check=True)

# 禁止
subprocess.run(f"ffmpeg -i {src} -o {dst}", shell=True)
```

## 最小权限

应用连数据库的账号按需授权：报表类只读账号、业务读写账号分离；禁止应用直连 root/sa。
