---
id: auth
title: 鉴权铁律
category: security
tags: [security, auth, 鉴权, token, jwt]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## Token 生命周期

- 登录签发 JWT：access token 有效期 ≤ 24h；refresh token ≤ 30 天。
- 密码哈希一律 bcrypt/argon2，禁止 md5/sha1 裸哈希。
- token 放 `Authorization: Bearer <token>` 头，禁止放 URL query。

## 服务端校验三件套

每个受保护端点必须：

```python
# 1. 身份有效（签名+过期）
current_user = get_current_user(token)

# 2. 账号状态（禁用/锁定直接拒绝）
if not current_user.is_active:
    raise BizError(2003, "account disabled")

# 三. 归属校验（越权防护见 authorization 条目）
form = db.get(Form, form_id)
if form.owner_id != current_user.id and not current_user.is_admin:
    raise BizError(3001, "not owner")
```

## 敏感操作二次确认

改密、换绑、删除资源等敏感操作要求重新验证密码或 2FA；管理员批量操作写审计日志。
