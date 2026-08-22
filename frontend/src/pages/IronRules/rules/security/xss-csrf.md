---
id: xss-csrf
title: XSS 与 CSRF 防护铁律
category: security
tags: [security, xss, csrf, 前端, 富文本, csp]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## XSS 三道防线

1. **默认转义**：React/Vue 输出自动转义——绕过手段（`dangerouslySetInnerHTML` / `v-html`）出现即 review 红牌，除非内容过净化器。
2. **富文本净化**：用户产出的富文本渲染前过 DOMPurify 白名单：

```typescript
import DOMPurify from 'dompurify'
const clean = DOMPurify.sanitize(dirtyHtml, { ALLOWED_TAGS: ['b', 'i', 'a', 'p', 'br'] })
```

3. **CSP 兜底**：响应头至少禁外联 script：

```
Content-Security-Policy: default-src 'self'; script-src 'self'
```

## URL 跳转防注入

```typescript
// 只允许 http/https 相对路径，拦 javascript:/data:
function safeUrl(u: string): string {
  return /^https?:\/\//.test(u) || u.startsWith('/') ? u : '#'
}
```

## CSRF

- 浏览器端 Cookie 会话（非 header token）必须防 CSRF：SameSite=Lax 起步，敏感操作加 CSRF token 或二次确认。
- Bearer token 放 Authorization 头的场景天然免疫 CSRF（跨站无法带自定义头），但仍要防 token 泄漏（XSS 是根因）。

## 存储型 XSS 高危点清单

表单填写内容 → 管理端回显、分享页、导出 HTML 报告、二维码 label——凡「写入再读出渲染」的链路都要过防线 1+2。
