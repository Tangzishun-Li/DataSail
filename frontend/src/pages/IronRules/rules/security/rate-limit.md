---
id: rate-limit
title: 限流与防滥用铁律
category: security
tags: [security, rate-limit, 限流, 防刷, 配额]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 必须限流的端点

| 类型 | 基线 |
|------|------|
| 登录/2FA 校验 | 同账号 5 次/分钟 + 同 IP 20 次/分钟，超限锁定 15 分钟 |
| 公开填写页提交 | 同 IP 10 次/分钟 + 表单级总量配额 |
| Webhook 接收 | 同源 60 次/分钟，超限返回 429 + Retry-After |
| 开放 API（API Key） | 按 Key 维度桶限流（如 100 次/分钟），响应头带 X-RateLimit-* |
| 文件上传 | 大小上限 + 频率限制双闸 |

## 实现要点

```python
# 固定窗口计数（Redis/内存均可），key = 端点标识 + 主体标识
def hit_limit(key: str, limit: int, window_s: int) -> bool:
    n = INCR(key)          # 首次设 EXPIRE window_s
    return n > limit       # True = 超限拒绝
```

- 超限一律 `429`（HTTP 层）或业务码 `4xxx` 段，附 Retry-After。
- 计数主体优先级：API Key > 用户ID > IP（伪造成本高的优先）。
- 分布式部署必须用共享存储计数（Redis），进程内存计数只算单实例。

## 防滥用补充

- 分页 `page_size` 上限强制 clamp（防一次拉全表）。
- 搜索接口加最小间隔或防抖提示。
- 公开资源 ID 不用连续自增暴露规模时，至少加签名参数防遍历。
