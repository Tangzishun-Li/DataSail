---
id: authorization
title: 越权防护铁律（IDOR）
category: security
tags: [security, 越权, idor, 权限, 归属校验]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 核心原则

**每个携带资源 ID 的请求都要做归属校验**——「登录了」≠「有权访问这个资源」。IDOR（越权 ID 遍历）是内部系统最高发漏洞。

## 三层校验模板

```python
def get_form_or_403(form_id: int, user: User) -> Form:
    form = db.get(Form, form_id)
    if not form:
        raise BizError(4004, "form not found")          # 1. 存在性
    if form.owner_id != user.id and not user.is_admin:   # 2. 归属/角色
        raise BizError(3001, "not owner")
    if form.deleted_at:
        raise BizError(4005, "form deleted")             # 3. 状态
    return form
```

## 高危场景清单

- **水平越权**：把 URL 里 `/forms/123` 改成 `/forms/124` 就能看到别人的 → 归属校验必须查 `owner_id == current_user.id`。
- **垂直越权**：普通用户调管理员接口 → 每个管理端点显式 `require_admin`，不靠前端隐藏入口。
- **间接对象引用**：分享页/填写页用随机 token 而非自增 ID，防遍历。
- **批量接口**：批量删除/导出要逐个校验归属，不能只校验第一个。

## 前端配合

前端隐藏无权限按钮只是体验优化，**不是防线**；后端才是唯一裁决者。前端 403 时统一跳转/提示，不要白屏。

## 测试要求

新增带资源 ID 的端点必须带越权用例：用户 A 的 token 访问用户 B 的资源 → 断言 3001。
