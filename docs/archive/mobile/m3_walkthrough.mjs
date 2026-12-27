// M3 设备模式走查（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5199 + backend @8000 已就绪；Edge 以 --remote-debugging-port=9225 启动。
// 用法：node docs/archive/mobile/m3_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'

const BASE = 'http://localhost:5299'
const DEBUG_PORT = 9225
const SHOTS = 'docs/screenshots/m3'
mkdirSync('docs/screenshots', { recursive: true })

let failures = 0
const ok = (m) => console.log('  ok:', m)
const bad = (m) => { failures++; console.log('  FAIL:', m) }
const assert = (cond, msg) => (cond ? ok(msg) : bad(msg))

/* ---------- CDP 底座（与 m1_walkthrough 同款） ---------- */
function getJson(path) {
  return new Promise((resolve, reject) => {
    import('node:http').then(({ default: http }) => {
      http.get({ host: '127.0.0.1', port: DEBUG_PORT, path }, (res) => {
        let d = ''
        res.on('data', (c) => (d += c))
        res.on('end', () => resolve(JSON.parse(d)))
      }).on('error', reject)
    })
  })
}

let msgId = 0
const pending = new Map()
let ws
const step = (m) => process.stderr.write(`\n[m3 ${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}\n`)
const T0 = Date.now()
function routeMessage(ev) {
  const msg = JSON.parse(ev.data)
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id)
    pending.delete(msg.id)
    msg.error ? p.rej(new Error(msg.error.message)) : p.res(msg.result)
  }
}
function send(method, params = {}, sessionId) {
  const id = ++msgId
  return new Promise((res, rej) => {
    pending.set(id, { res, rej })
    ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }))
    setTimeout(() => {
      if (pending.has(id)) { pending.delete(id); rej(new Error(`cdp timeout: ${method}`)) }
    }, 12000)
  })
}
async function evalJs(expression, sessionId) {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true }, sessionId)
  if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text).slice(0, 300))
  return r.result?.value
}
async function waitFor(expression, sessionId, timeoutMs = 15000, label = expression) {
  const t0 = Date.now()
  while (Date.now() - t0 < timeoutMs) {
    try {
      if ((await evalJs(expression, sessionId)) === true) return true
    } catch {}
    await new Promise((r) => setTimeout(r, 350))
  }
  return false
}
async function shot(path_, sessionId) {
  await evalJs(`document.querySelectorAll('.pointer-events-none.fixed.bottom-4.right-4 button').forEach(b => b.click()); 'ok'`, sessionId).catch(() => {})
  await new Promise((r) => setTimeout(r, 250))
  const s = await send('Page.captureScreenshot', { format: 'png' }, sessionId)
  writeFileSync(path_, Buffer.from(s.data, 'base64'))
  ok(`截图 ${path_}`)
}
async function click(x, y, sessionId) {
  const base = { x: Math.round(x), y: Math.round(y), button: 'left', clickCount: 1 }
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', ...base, buttons: 1 }, sessionId)
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...base, buttons: 0 }, sessionId)
}

/* ---------- 登录 ---------- */
async function apiLogin() {
  const { default: http } = await import('node:http')
  const body = JSON.stringify({ username: 'admin', password: 'admin123' })
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: '127.0.0.1', port: 8301, path: '/api/auth/login', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } },
      (res) => {
        let d = ''
        res.on('data', (c) => (d += c))
        res.on('end', () => resolve(JSON.parse(d).access_token))
      },
    )
    req.on('error', reject)
    req.end(body)
  })
}

;(async () => {
/* ---------- 主流程 ---------- */
const ver = await getJson('/json/version')
ws = new WebSocket(ver.webSocketDebuggerUrl)
await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej) })
ws.addEventListener('message', routeMessage)

const { targetId } = await send('Target.createTarget', { url: 'about:blank' })
const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
await send('Page.enable', {}, sessionId)

async function setViewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: w < 500 }, sessionId)
  await send('Emulation.setTouchEmulationEnabled', { enabled: w < 500, maxTouchPoints: 5 }, sessionId)
}
async function nav(url) {
  step(`nav → ${url}`)
  const u = new URL(url)
  const before = await evalJs('location.origin + location.pathname + location.search', sessionId).catch(() => '')
  const sameDoc = before === u.origin + u.pathname + u.search
  await send('Page.navigate', { url }, sessionId)
  if (!sameDoc) {
    await waitFor(`location.href.indexOf(${JSON.stringify(u.origin + u.pathname)}) === 0 && !!document.body && document.body.children.length > 0`, sessionId, 20000)
  }
  await new Promise((r) => setTimeout(r, sameDoc ? 450 : 700))
}
/* 点击含指定文本的按钮（在给定容器选择器内查找） */
async function clickBtnByText(text, scopeSel, sessionId) {
  return evalJs(`(() => {
    const scope = ${JSON.stringify(scopeSel)} ? document.querySelector(${JSON.stringify(scopeSel)}) : document
    if (!scope) return false
    const btns = [...scope.querySelectorAll('button')]
    const b = btns.find(el => el.textContent.replace(/\\s+/g, '') === ${JSON.stringify(text)})
    if (!b) return false
    b.click()
    return true
  })()`, sessionId)
}

const token = await apiLogin()
if (!token) { console.error('登录失败'); process.exit(1) }
step(`登录 ok`)
await nav(`${BASE}/`)
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)

/* ================= 桌面回归 1280×800 ================= */
console.log('[desktop 1280×800]')
await setViewport(1280, 800)

// Flows 桌面：五按钮顶栏 + 视图切换 Segmented 在位
await nav(`${BASE}/#/flows`)
assert(await waitFor(`!!document.querySelector('[data-testid="flows-view"]') || [...document.querySelectorAll('button')].some(b => b.textContent.trim()==='卡片')`, sessionId), '桌面 Flows 页头渲染')
assert(await evalJs(`[...document.querySelectorAll('button')].some(b => b.textContent.includes('从模板新建')) && [...document.querySelectorAll('button')].some(b => b.textContent.includes('分享管理')) && [...document.querySelectorAll('button')].some(b => b.textContent.includes('通知订阅'))`, sessionId), '桌面五按钮工具栏在位')
assert(await evalJs(`!document.querySelector('header button[aria-label="更多操作"]')`, sessionId), '桌面无页头更多钮')
assert(await evalJs(`!!document.querySelector('.grid.gap-3') && [...document.querySelectorAll('button')].some(b => b.textContent.trim()==='卡片')`, sessionId), '桌面卡片视图渲染（默认视图偏好）')

// DataSources 桌面：page-head 四按钮
await nav(`${BASE}/#/datasources`)
assert(await waitFor(`!!document.querySelector('.page-head')`, sessionId), '桌面数据源 page-head 在位')
assert(await evalJs(`[...document.querySelectorAll('.page-head button')].map(b=>b.textContent.trim()).join(',')`, sessionId) === '全部测试,导出,导入,新增数据源', '桌面四按钮原样')
assert(await evalJs(`!!document.querySelector('[data-testid="ds-search"]')`, sessionId), '桌面搜索框在位')

// ApiKeys 桌面：page-head + 表格 11 列
await nav(`${BASE}/#/apikeys`)
assert(await waitFor(`!!document.querySelector('.page-head')`, sessionId), '桌面 APIKey page-head 在位')
assert(await waitFor(`!!document.querySelector('table.tbl')`, sessionId, 10000), '桌面 Key 表格在位')
assert(await evalJs(`!!document.querySelector('form.card')`, sessionId), '桌面创建表单 sm:grid-cols-5 在位')

/* ================= 移动走查 390×844 ================= */
console.log('[mobile 390×844]')
await setViewport(390, 844)

/* ---- FlowsPage ---- */
await nav(`${BASE}/#/flows`)
assert(await waitFor(`!!document.querySelector('header h1')`, sessionId), 'Flows 手机 sticky 页头出现')
assert(await evalJs(`document.querySelector('header h1').textContent === '流程'`, sessionId), '页头标题=流程')
assert(await evalJs(`!!document.querySelector('[data-testid="flows-mobile-create"]') && !!document.querySelector('[data-testid="flows-mobile-more"]')`, sessionId), '「新建+更多」双钮在位')
assert(await evalJs(`![...document.querySelectorAll('button')].some(b => ['导入','分享管理','通知订阅'].includes(b.textContent.trim()))`, sessionId), '次要按钮已折叠进菜单')
assert(await evalJs(`!!document.querySelector('input[inputmode="search"], input[aria-label="搜索流程"]')`, sessionId), 'sticky 搜索横条在位')
assert(await evalJs(`[...document.querySelectorAll('input[placeholder="搜索流程…"]')].filter(i => !!(i.offsetWidth || i.offsetHeight || i.getClientRects().length)).length === 1`, sessionId), '手机仅 sticky 搜索框可见（桌面框 max-md:hidden）')
assert(await evalJs(`![...document.querySelectorAll('button')].some(b => b.textContent.trim() === '列表')`, sessionId), '手机无视图切换（恒卡片）')
// 流程卡网格：名称+徽标+运行入口+更多
assert(await waitFor(`!!document.querySelector('[data-testid^="flow-card-"]')`, sessionId), '流程卡网格渲染')
assert(await evalJs(`!!document.querySelector('[data-testid^="flow-more-"]')`, sessionId), '卡上「⋯」更多钮在位')
await shot(`${SHOTS}_mobile_flows.png`, sessionId)
// 点卡 ⋯ → ActionSheet 六动作（复用 menuItemsFor）
const moreBtn = '[data-testid^="flow-more-"]'
await evalJs(`document.querySelector(${JSON.stringify(moreBtn)}).click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
assert(await evalJs(`!!document.querySelector('div[role="dialog"]')`, sessionId), '点 ⋯ 弹出 ActionSheet')
const sheetTxt = await evalJs(`document.querySelector('div[role="dialog"]').innerText`, sessionId)
for (const t of ['打开', '重命名', '归档', '删除']) assert(sheetTxt.includes(t), `ActionSheet 含「${t}」`)
await click(195, 120, sessionId)
await new Promise((r) => setTimeout(r, 400))
assert(await evalJs(`!document.querySelector('div[role="dialog"]')`, sessionId), '遮罩关闭 ActionSheet')
// 批量模式：勾选 → BatchActionBar 浮底
await evalJs(`document.querySelector('[data-testid^="flow-check-"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 350))
assert(await evalJs(`[...document.querySelectorAll('span')].some(s => s.textContent.trim().startsWith('已选'))`, sessionId), '浮底批量条出现（已选计数）')
assert(await evalJs(`!!document.querySelector('div.fixed.bottom-0')`, sessionId), 'BatchActionBar 贴底悬浮')
await shot(`${SHOTS}_mobile_flows_batch.png`, sessionId)
await evalJs(`document.querySelector('div.fixed.bottom-0 button[aria-label="取消批量模式"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 300))

/* ---- DataSourcesPage ---- */
await nav(`${BASE}/#/datasources`)
assert(await waitFor(`!!document.querySelector('header h1')`, sessionId), '数据源手机页头出现')
assert(await evalJs(`document.querySelector('header h1').textContent === '数据源'`, sessionId), '页头标题=数据源')
assert(await evalJs(`!!document.querySelector('[data-testid="ds-mobile-create"]')`, sessionId), '「新增」主钮在位')
assert(await evalJs(`!!document.querySelector('[data-testid="ds-mobile-more"]')`, sessionId), '「⋯」更多钮在位')
assert(await evalJs(`!!document.querySelector('[data-testid="ds-search"]')`, sessionId), '搜索框复用 ds-search testid')
assert(await evalJs(`![...document.querySelectorAll('.page-head button')].length`, sessionId), '桌面 page-head 未在手机渲染')
// 卡片网格 + 状态徽标
assert(await waitFor(`!!document.querySelector('[data-testid^="ds-card-"]')`, sessionId), '数据源卡网格渲染（2 条种子数据）')
assert(await evalJs(`document.querySelectorAll('[data-testid^="ds-card-"]').length === 2`, sessionId), '两张数据源卡')
assert(await evalJs(`(() => {
  const c = document.querySelector('[data-testid^="ds-card-"]')
  return c.innerText.includes('MySQL') && c.innerText.includes('10.0.0.11')
})()`, sessionId), '卡内类型徽标+连接信息')
await shot(`${SHOTS}_mobile_datasources.png`, sessionId)
// 点卡 → ActionSheet 六动作
await evalJs(`document.querySelector('[data-testid^="ds-card-"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
const dsSheet = await evalJs(`document.querySelector('div[role="dialog"]')?.innerText || ''`, sessionId)
for (const t of ['浏览表结构', '测试连接', '测试历史', '编辑', '复制为副本', '删除']) assert(dsSheet.includes(t), `数据源 ActionSheet 含「${t}」`)
await click(195, 100, sessionId)
await new Promise((r) => setTimeout(r, 300))
// 页头更多 → 导入/导出/全部测试
await evalJs(`document.querySelector('[data-testid="ds-mobile-more"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
const dsMore = await evalJs(`document.querySelector('div[role="dialog"]')?.innerText || ''`, sessionId)
for (const t of ['全部测试', '导出定义 JSON', '导入定义 JSON']) assert(dsMore.includes(t), `页头更多菜单含「${t}」`)
await click(195, 80, sessionId)
await new Promise((r) => setTimeout(r, 300))
// 新增主钮 → 表单弹窗
await evalJs(`document.querySelector('[data-testid="ds-mobile-create"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
assert(await evalJs(`!!document.querySelector('div[role="dialog"] form')`, sessionId), '新增弹窗打开')
await evalJs(`[...document.querySelectorAll('div[role="dialog"] button')].find(b => b.textContent.trim()==='取消')?.click()`, sessionId)
await new Promise((r) => setTimeout(r, 300))

/* ---- ApiKeysPage ---- */
await nav(`${BASE}/#/apikeys`)
assert(await waitFor(`!!document.querySelector('header h1')`, sessionId), 'APIKey 手机页头出现')
assert(await evalJs(`document.querySelector('header h1').textContent === 'API Key'`, sessionId), '页头标题=API Key')
assert(await evalJs(`!document.querySelector('table.tbl')`, sessionId), '表格未在手机渲染')
assert(await waitFor(`!!document.querySelector('[data-testid^="apikey-card-"]')`, sessionId), 'Key 卡列表渲染（2 条种子）')
assert(await evalJs(`document.querySelectorAll('[data-testid^="apikey-card-"]').length === 2`, sessionId), '两张 Key 卡')
// 卡信息：脱敏前缀 + 复制钮 40px + 过期徽标
assert(await evalJs(`(() => {
  const c = document.querySelector('[data-testid^="apikey-card-"]')
  return c.innerText.includes('sk-m3') 
})()`, sessionId), '卡上脱敏 key 前缀')
const copyBox = await evalJs(`(() => {
  const b = document.querySelector('[data-testid^="apikey-copy-"]')
  const r = b.getBoundingClientRect()
  return { w: Math.round(r.width), h: Math.round(r.height) }
})()`, sessionId)
assert(copyBox.w >= 40 && copyBox.h >= 40, `复制按钮触控化 ${copyBox.w}×${copyBox.h} ≥40`)
assert(await evalJs(`document.body.innerText.includes('天后过期')`, sessionId), '即将过期徽标展示')
assert(await evalJs(`document.body.innerText.includes('永久')`, sessionId), '永久 Key 到期列展示')
await shot(`${SHOTS}_mobile_apikeys.png`, sessionId)
// 复制钮点击不冒泡开 sheet
await evalJs(`document.querySelector('[data-testid^="apikey-copy-"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 400))
assert(await evalJs(`!document.querySelector('div[role="dialog"][aria-modal] .ds-sheet-in, div[role="dialog"].mx-2')`, sessionId), '复制钮未误触 ActionSheet')
// 点卡 → ActionSheet 六动作
await evalJs(`document.querySelector('[data-testid^="apikey-card-"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
const keySheet = await evalJs(`document.querySelector('div[role="dialog"]')?.innerText || ''`, sessionId)
for (const t of ['测试调用', '编辑', '调试', '调用明细', '轮换', '删除']) assert(keySheet.includes(t), `Key ActionSheet 含「${t}」`)
await click(195, 100, sessionId)
await new Promise((r) => setTimeout(r, 300))
// 页头更多 → 打开调试台
await evalJs(`document.querySelector('[data-testid="apikey-mobile-more"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 450))
const keyMore = await evalJs(`document.querySelector('div[role="dialog"]')?.innerText || ''`, sessionId)
assert(keyMore.includes('打开调试台'), '页头更多含「打开调试台」')
await click(195, 80, sessionId)
await new Promise((r) => setTimeout(r, 300))
// 创建表单单列化 + 输入 ≥16px
assert(await evalJs(`(() => {
  const f = document.querySelector('form.card')
  if (!f) return false
  const inp = f.querySelector('input[placeholder*="Key 名称"]')
  if (!inp) return false
  const cs = getComputedStyle(inp)
  return parseFloat(cs.fontSize) >= 16 && f.offsetHeight < 700
})()`, sessionId), '表单单列且输入字号 ≥16px（防 iOS 缩放）')
await shot(`${SHOTS}_mobile_apikeys_form.png`, sessionId)

await send('Target.closeTarget', { targetId }).catch(() => {})
ws.close()
console.log(failures === 0 ? '\n全部通过 ✓' : `\n${failures} 项失败 ✗`)
process.exit(failures === 0 ? 0 : 1)
})().catch((e) => { console.error('FATAL', e?.message || e); process.exit(1) })
