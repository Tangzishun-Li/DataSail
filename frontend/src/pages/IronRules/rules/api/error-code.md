---
id: error-code
title: 统一返回结构 + 错误码铁律
category: api
tags: [api, error, 错误码, 返回结构, envelope]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 统一信封

所有接口（含报错）HTTP 状态码正常返回 200 时也必须带业务码；网关层错误（401/404/500）除外。

```json
{ "code": 0, "msg": "ok", "data": {} }
```

## 错误码分段表

| 分段 | 含义 | 示例 |
|------|------|------|
| 0 | 成功 | 0 |
| 1000-1999 | 参数错误 | 1001 缺参 / 1002 格式非法 |
| 2000-2999 | 认证失败 | 2001 未登录 / 2002 token 过期 |
| 3000-3999 | 权限不足 | 3001 非资源属主 / 3002 非管理员 |
| 4000-4999 | 业务规则拒绝 | 4001 重名 / 4002 配额用尽 |
| 5000-5999 | 系统内部错误 | 5001 数据库异常 |

- 新错误码必须先在本表登记再使用；禁止私开分段。
- `msg` 面向开发者（英文或中文均可），用户可见文案走前端映射，不直接透出 msg。

## 前端解析约定

```typescript
interface Envelope<T> { code: number; msg: string; data: T }

const res = await fetch(url).then((r) => r.json()) as Envelope<unknown>
if (res.code !== 0) throw new ApiError(res.code, res.msg)
```

## Python 侧抛错约定

```python
class BizError(Exception):
    def __init__(self, code: int, msg: str):
        self.code, self.msg = code, msg

raise BizError(4001, "form title duplicated")
```
