/**
 * OrgSwitcher.test.tsx — orgspace P3-F 顶栏组织切换器内联单元测试。
 *
 * 仓库无 vitest（轨道文本锁定技术栈），沿用 notify.test.ts / FormEmbedPreviewPage.test.tsx
 * 的内联断言风格：纯函数逻辑直接断言；React 渲染由 tsc 类型检查 + 手工冒烟覆盖。
 * Node 环境无 window/localStorage，先垫最小桩再动态 import 被测模块。
 *
 * 用法：cd frontend && npx jiti src/__tests__/OrgSwitcher.test.tsx
 */

async function main() {
  /* ---------- 环境桩（必须在 import 被测模块之前就位） ---------- */
  const g = globalThis as Record<string, unknown>
  if (!g.window) g.window = globalThis
  const store = new Map<string, string>()
  if (!g.localStorage) {
    g.localStorage = {
      getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
      setItem: (k: string, v: string) => void store.set(k, String(v)),
      removeItem: (k: string) => void store.delete(k),
      clear: () => void store.clear(),
    }
  }

  const { getCurrentOrgId, setCurrentOrgId, clearCurrentOrgId } = await import('../api/client')
  const { orgsApi } = await import('../api/orgs')

  let passed = 0
  let failed = 0
  function assert(name: string, ok: boolean, detail = '') {
    if (ok) {
      passed++
      console.log(`  PASS ${name}`)
    } else {
      failed++
      console.log(`  FAIL ${name}${detail ? ' [' + detail + ']' : ''}`)
    }
  }

  /* ---------- 组织上下文（client.ts）：localStorage 语义 ---------- */

  assert('默认=个人空间(null)', getCurrentOrgId() === null)

  setCurrentOrgId(7)
  assert('选中组织后可读回', getCurrentOrgId() === 7)
  assert('存储键名为 current_org_id', store.get('current_org_id') === '7')

  setCurrentOrgId(null)
  assert('切回个人空间移除键', getCurrentOrgId() === null && !store.has('current_org_id'))

  // 脏值容错：localStorage 手改不产生伪造头
  store.set('current_org_id', 'abc')
  assert('脏值(非数字)按个人空间处理', getCurrentOrgId() === null)
  store.set('current_org_id', '-3')
  assert('负数 id 按个人空间处理', getCurrentOrgId() === null)
  store.set('current_org_id', '3.5')
  assert('小数按个人空间处理', getCurrentOrgId() === null)
  clearCurrentOrgId()
  assert('clearCurrentOrgId 清理干净', getCurrentOrgId() === null)

  /* ---------- orgsApi：端点封装形状对照 §6 契约 ---------- */
  // 拦截 fetch 记录入参后返回固定响应，逐条核对路径/方法/请求体。

  const calls: Array<{ url: string; init: RequestInit }> = []
  g.fetch = (async (url: string | URL, init?: RequestInit) => {
    /* 归一化：fetch 默认 GET，被测代码纯 GET 不显式传 method——记录时补默认值便于断言 */
    calls.push({ url: String(url), init: { method: 'GET', ...(init ?? {}) } })
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }) as unknown as typeof fetch

  // X-Org-Id 注入断言依赖 apiReady 已 resolve——Tauri 探测在非 Tauri 环境立即完成。
  await import('../api/client').then((m) => m.apiReady)

  await orgsApi.create('研发部', '说明')
  const c0 = calls[0]
  assert('create: POST /api/orgs', c0.url.endsWith('/api/orgs') && c0.init.method === 'POST')
  assert(
    'create: 请求体含 name/description',
    String(c0.init.body).includes('"name":"研发部"') && String(c0.init.body).includes('"description":"说明"'),
  )
  assert('create: 个人空间不带 X-Org-Id 头', !(c0.init.headers as Record<string, string>)['X-Org-Id'])

  setCurrentOrgId(42)
  await orgsApi.list()
  const c1 = calls[1]
  assert('list: GET /api/orgs', c1.url.endsWith('/api/orgs') && c1.init.method === 'GET')
  assert('list: 组织上下文注入 X-Org-Id: 42', (c1.init.headers as Record<string, string>)['X-Org-Id'] === '42')

  await orgsApi.get(42)
  assert('get: GET /api/orgs/{id}', calls[2].url.endsWith('/api/orgs/42') && calls[2].init.method === 'GET')

  await orgsApi.update(42, { name: '新名' })
  const c3 = calls[3]
  assert('update: PATCH /api/orgs/{id}', c3.url.endsWith('/api/orgs/42') && c3.init.method === 'PATCH')
  assert('update: body 含 name', String(c3.init.body).includes('"name":"新名"'))

  await orgsApi.remove(42, '研发部')
  const c4 = calls[4]
  assert(
    'remove: DELETE /api/orgs/{id}?confirm=组织名',
    c4.url.includes('/api/orgs/42?confirm=') && decodeURIComponent(c4.url.split('confirm=')[1]) === '研发部' && c4.init.method === 'DELETE',
  )

  await orgsApi.listMembers(42)
  assert(
    'listMembers: GET /api/orgs/{id}/members',
    calls[5].url.endsWith('/api/orgs/42/members') && calls[5].init.method === 'GET',
  )

  await orgsApi.updateMemberRole(42, 9, 'viewer')
  const c6 = calls[6]
  assert(
    'updateMemberRole: PATCH members/{mid}',
    c6.url.endsWith('/api/orgs/42/members/9') && c6.init.method === 'PATCH' && String(c6.init.body).includes('"role":"viewer"'),
  )

  await orgsApi.removeMember(42, 9)
  assert(
    'removeMember: DELETE members/{mid}',
    calls[7].url.endsWith('/api/orgs/42/members/9') && calls[7].init.method === 'DELETE',
  )

  await orgsApi.createInvite(42, 'editor', 72)
  const c8 = calls[8]
  assert(
    'createInvite: POST invites',
    c8.url.endsWith('/api/orgs/42/invites') &&
      c8.init.method === 'POST' &&
      String(c8.init.body).includes('"role":"editor"') &&
      String(c8.init.body).includes('"expires_hours":72'),
  )

  await orgsApi.listInvites(42)
  assert(
    'listInvites: GET invites',
    calls[9].url.endsWith('/api/orgs/42/invites') && calls[9].init.method === 'GET',
  )

  await orgsApi.revokeInvite(42, 11)
  assert(
    'revokeInvite: DELETE invites/{iid}',
    calls[10].url.endsWith('/api/orgs/42/invites/11') && calls[10].init.method === 'DELETE',
  )

  await orgsApi.previewInvite('tok/en+1')
  assert(
    'previewInvite: GET /api/invites/{token} 且 token 编码',
    calls[11].url.endsWith('/api/invites/tok%2Fen%2B1') && calls[11].init.method === 'GET',
  )

  await orgsApi.acceptInvite('tok/en+1')
  assert(
    'acceptInvite: POST /api/invites/{token}/accept',
    calls[12].url.endsWith('/api/invites/tok%2Fen%2B1/accept') && calls[12].init.method === 'POST',
  )

  await orgsApi.listChanges(42, { entity_type: 'flow', actor_id: 3, limit: 20 })
  const c13 = calls[13]
  assert(
    'listChanges: GET changes 带过滤参数',
    c13.url.includes('/api/orgs/42/changes?') &&
      c13.url.includes('entity_type=flow') &&
      c13.url.includes('actor_id=3') &&
      c13.url.includes('limit=20'),
  )

  await orgsApi.listChanges(42)
  assert(
    'listChanges: 无参数时无 query string',
    calls[14].url.endsWith('/api/orgs/42/changes'),
  )

  /* ---------- 总结 ---------- */

  console.log(`\n  TOTAL ${passed + failed}  PASSED ${passed}  FAILED ${failed}`)
  if (failed) process.exit(1)
}

void main()
