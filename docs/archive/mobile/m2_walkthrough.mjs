// M2 设备模式走查（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5211 + backend @8000 已就绪；Edge 以 --remote-debugging-port=9225 启动。
// 用法：node docs/archive/mobile/m2_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5211'
const DEBUG_PORT = 9225
const SHOTS = 'docs/screenshots/m2'
mkdirSync('docs/screenshots', { recursive: true })

let failures = 0
const ok = (m) => console.log('  ok:', m)
const bad = (m) => { failures++; console.log('  FAIL:', m) }
const assert = (cond, msg) => (cond ? ok(msg) : bad(msg))

/* ---------- CDP 底座 ---------- */
let locationHref = ''
let authToken = ''
let currentViewport = null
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
const step = (m) => process.stderr.write(`\n[m2 ${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}\n`)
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
    }, 15000)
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
  try {
    await evalJs(`document.querySelectorAll('.pointer-events-none.fixed.bottom-4.right-4 button').forEach(b => b.click()); 'ok'`, sessionId).catch(() => {})
    await new Promise((r) => setTimeout(r, 250))
    const s = await send('Page.captureScreenshot', { format: 'png' }, sessionId)
    writeFileSync(path_, Buffer.from(s.data, 'base64'))
    ok(`截图 ${path_}`)
  } catch (e) {
    // 会话瞬断：重建 target+session，恢复登录态与视口后重截
    try {
      const { targetId: tid } = await send('Target.createTarget', { url: locationHref || 'about:blank' })
      const at = await send('Target.attachToTarget', { targetId: tid, flatten: true })
      sessionId = at.sessionId
      await send('Page.enable', {}, sessionId)
      if (currentViewport) {
        await send('Emulation.setDeviceMetricsOverride', { width: currentViewport[0], height: currentViewport[1], deviceScaleFactor: 2, mobile: currentViewport[0] < 500 }, sessionId)
        await send('Emulation.setTouchEmulationEnabled', { enabled: currentViewport[0] < 500, maxTouchPoints: 5 }, sessionId)
      }
      await evalJs(`
        localStorage.setItem('datasail_token', ${JSON.stringify(authToken || token)});
        localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
        'set'`, sessionId)
      if (locationHref) await send('Page.navigate', { url: locationHref }, sessionId)
      await new Promise((r) => setTimeout(r, 2500))
      const s2 = await send('Page.captureScreenshot', { format: 'png' }, sessionId)
      writeFileSync(path_, Buffer.from(s2.data, 'base64'))
      ok(`截图 ${path_}（会话自愈重截）`)
    } catch (e2) {
      bad(`截图失败 ${path_}: ${String(e2.message).slice(0, 80)}`)
    }
  }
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
      { host: '127.0.0.1', port: 8000, path: '/api/auth/login', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } },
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
let { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
await send('Page.enable', {}, sessionId)

async function setViewport(w, h) {
  currentViewport = [w, h]
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: w < 500 }, sessionId)
  await send('Emulation.setTouchEmulationEnabled', { enabled: w < 500, maxTouchPoints: 5 }, sessionId)
}
async function nav(url) {
  step(`nav → ${url}`)
  locationHref = url
  const u = new URL(url)
  const before = await evalJs('location.origin + location.pathname + location.search', sessionId).catch(() => '')
  const sameDoc = before === u.origin + u.pathname + u.search
  try {
    await send('Page.navigate', { url }, sessionId)
  } catch (e) {
    // 会话被 Edge 回收：重建 target 并重登 localStorage
    const { targetId: tid2 } = await send('Target.createTarget', { url: url })
    const at2 = await send('Target.attachToTarget', { targetId: tid2, flatten: true })
    sessionId = at2.sessionId
    await send('Page.enable', {}, sessionId)
    await applyViewport()
    await evalJs(`
      localStorage.setItem('datasail_token', ${JSON.stringify(authToken || token)});
      localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
      'set'`, sessionId)
    await send('Page.navigate', { url }, sessionId)
    return
  }
  if (!sameDoc) {
    await waitFor(`location.href.indexOf(${JSON.stringify(u.origin + u.pathname)}) === 0 && !!document.body && document.body.children.length > 0`, sessionId, 20000)
  }
  await new Promise((r) => setTimeout(r, sameDoc ? 450 : 700))
}
async function applyViewport() {
  const m = currentViewport
  if (!m) return
  await send('Emulation.setDeviceMetricsOverride', { width: m[0], height: m[1], deviceScaleFactor: 2, mobile: m[0] < 500 }, sessionId)
  await send('Emulation.setTouchEmulationEnabled', { enabled: m[0] < 500, maxTouchPoints: 5 }, sessionId)
}

const noHScroll = `document.documentElement.scrollWidth <= window.innerWidth + 1 && document.body.scrollWidth <= window.innerWidth + 1`

const token = await apiLogin()
authToken = token
if (!token) { console.error('登录失败'); process.exit(1) }
step(`登录 ok`)
await nav(`${BASE}/`)
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(authToken || token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)

/* ---------- 桌面回归 1280×800 ---------- */
console.log('[desktop 1280×800]')
await setViewport(1280, 800)

await nav(`${BASE}/#/schedules`)
assert(await waitFor(`document.querySelectorAll('table.tbl').length >= 1`, sessionId, 15000), '桌面调度页表格在位')
assert(await evalJs(`(() => { const els = [...document.querySelectorAll('[data-testid="schedule-card"]')]; return els.length === 0 || els.every(e => getComputedStyle(e).display === 'none') })()`, sessionId), '桌面调度卡隐藏（表格形态）')
assert(await evalJs(`!!document.querySelector('[data-testid="batch-toolbar"], .page-head')`, sessionId), '桌面 page-head 工具栏在位')
await shot(`${SHOTS}_desktop_schedules.png`, sessionId)

await nav(`${BASE}/#/monitor`)
assert(await waitFor(`document.querySelectorAll('[data-testid="trend-card"]').length === 1 || document.body.innerText.includes('还没有运行记录')`, sessionId, 25000), '桌面监控页渲染（趋势卡或空态）')
assert(await evalJs(`(() => { const el = document.querySelector('[data-testid="runs-mobile-list"]'); return !el || getComputedStyle(el).display === 'none' })()`, sessionId), '桌面运行卡列表隐藏（表格形态）')
await evalJs(`(() => { const cards = [...document.querySelectorAll('.card')]; const c = cards.find(x => x.innerText.includes('运行历史')); if (c) c.scrollIntoView({ block: 'center' }); return 'ok' })()`, sessionId).catch(() => {})
assert(await waitFor(`document.querySelectorAll('table.tbl').length >= 1`, sessionId, 20000), '桌面运行历史表格在位')
await shot(`${SHOTS}_desktop_monitor.png`, sessionId)

await nav(`${BASE}/#/`)
assert(await waitFor(`document.querySelectorAll('[data-testid="dashboard-page"]').length === 1`, sessionId, 15000), '桌面工作台在位')
assert((await evalJs(`document.body.innerText.includes('早上好') || document.body.innerText.includes('下午好') || document.body.innerText.includes('晚上好') || document.body.innerText.includes('中午好') || document.body.innerText.includes('夜深了')`, sessionId)), '桌面问候语在位')
await shot(`${SHOTS}_desktop_dashboard.png`, sessionId)

/* ---------- 移动走查 390×844 ---------- */
console.log('[mobile 390×844]')
await setViewport(390, 844)

// 1. 调度页：卡列表 + 无横向滚动 + 空态/骨架不出现
await nav(`${BASE}/#/schedules`)
assert(await waitFor(`document.querySelectorAll('[data-testid="schedule-card"]').length >= 1`, sessionId, 15000), '移动调度卡列表出现')
const schedCards = await evalJs(`document.querySelectorAll('[data-testid="schedule-card"]').length`, sessionId)
assert(await evalJs(noHScroll, sessionId), '调度页 390 无横向滚动')
assert(await evalJs(`document.querySelectorAll('table.tbl').length`, sessionId) === 0, '移动无桌面表格')
assert(await evalJs(`document.body.innerText.includes('启用') && document.body.innerText.includes('暂停')`, sessionId), '调度卡状态徽章在位')
await shot(`${SHOTS}_mobile_schedules.png`, sessionId)

// 2. 调度卡 → ActionSheet（点卡片）
const cardBox = await evalJs(`(() => { const el = document.querySelectorAll('[data-testid="schedule-card"]')[0]; const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 } })()`, sessionId)
await click(cardBox.x, cardBox.y, sessionId)
await new Promise((r) => setTimeout(r, 500))
assert(await evalJs(`!!document.querySelector('[role="dialog"][aria-modal="true"]')`, sessionId), '点调度卡出 ActionSheet')
const sheetText = await evalJs(`document.querySelector('[role="dialog"]')?.innerText || ''`, sessionId)
assert(String(sheetText).includes('立即运行'), 'ActionSheet 含立即运行')
assert(String(sheetText).includes('删除'), 'ActionSheet 含删除')
await shot(`${SHOTS}_mobile_schedule_sheet.png`, sessionId)
await click(195, 120, sessionId)
await new Promise((r) => setTimeout(r, 400))
assert(await evalJs(`!document.querySelector('[role="dialog"][aria-modal="true"]')`, sessionId), '遮罩关闭 ActionSheet')

// 3. 监控页：页头 + 统计卡 2 列 + 运行卡列表 + 筛选区 + 无横向滚动
await nav(`${BASE}/#/monitor`)
await evalJs(`(() => { const el = document.querySelector('[data-testid="runs-mobile-list"]'); if (el) el.scrollIntoView({ block: 'start' }); return 'ok' })()`, sessionId).catch(() => {})
assert(await waitFor(`document.querySelectorAll('[data-testid="run-card"]').length >= 1 || document.body.innerText.includes('还没有运行记录') || document.body.innerText.includes('没有符合条件的运行记录')`, sessionId, 25000), '监控页移动形态渲染（运行卡或空态）')
assert(await evalJs(`!!document.querySelector('header.sticky')`, sessionId), '监控页 MobilePageHeader 在位')
assert(await evalJs(`!!document.querySelector('[data-testid="run28e-keyword"]')`, sessionId), '关键词筛选在位（移动）')
assert(await evalJs(noHScroll, sessionId), '监控页 390 无横向滚动')
const runCards = await evalJs(`[...document.querySelectorAll('[data-testid="run-card"]')].filter(e => getComputedStyle(e).display !== 'none').length`, sessionId)
console.log(`    （移动运行卡数：${runCards}）`)
await shot(`${SHOTS}_mobile_monitor.png`, sessionId)

// 4. 监控页点运行卡 → RunDetailDrawer 全宽抽屉
if (runCards > 0) {
  await evalJs(`document.querySelector('[data-testid="run-card"]').scrollIntoView({ block: 'center' }); 'ok'`, sessionId)
  await new Promise((r) => setTimeout(r, 600))
  const rc = await evalJs(`(() => { const el = document.querySelector('[data-testid="run-card"]'); const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 } })()`, sessionId)
  await click(rc.x, rc.y, sessionId)
  const drawerOpened = await waitFor(`!!document.querySelector('[data-testid="run-detail-drawer"]')`, sessionId, 8000)
  assert(drawerOpened, '点运行卡出 RunDetailDrawer')
  if (drawerOpened) {
    const dw = await evalJs(`(() => { const el = document.querySelector('[data-testid="run-detail-drawer"] > div'); return el ? el.getBoundingClientRect().width : 0 })()`, sessionId)
    assert(dw >= 380, `抽屉窄屏全宽（width=${dw}）`)
    await shot(`${SHOTS}_mobile_run_drawer.png`, sessionId)
    await click(60, 200, sessionId)
    await new Promise((r) => setTimeout(r, 400))
  }
} else {
  ok('（无运行数据，跳过抽屉走查）')
}

// 5. 工作台：欢迎卡+统计 2 列+风险/调度/最近运行/流程区块 + 无横向滚动
await nav(`${BASE}/#/`)
assert(await waitFor(`document.querySelectorAll('[data-testid="dashboard-page"]').length === 1 && document.querySelectorAll('[data-testid="stat-card"]').length >= 1`, sessionId, 20000), '工作台移动形态渲染')
const statBoxes = await evalJs(`(() => { const els = [...document.querySelectorAll('[data-testid="stat-card"]')]; return els.slice(0,2).map(e => e.getBoundingClientRect().y) })()`, sessionId)
assert(statBoxes.length === 2 && Math.abs(statBoxes[0] - statBoxes[1]) < 2, `统计卡前两张同行（2 列，Δy=${statBoxes.length===2 ? Math.abs(statBoxes[0]-statBoxes[1]).toFixed(1) : 'n/a'}）`)
assert(await evalJs(`document.body.innerText.includes('待办与风险')`, sessionId), '风险区块在位')
assert(await evalJs(`document.body.innerText.includes('最近运行')`, sessionId), '最近运行区块在位')
assert(await evalJs(`document.body.innerText.includes('最近流程')`, sessionId), '最近流程区块在位')
assert(await evalJs(noHScroll, sessionId), '工作台 390 无横向滚动')
await shot(`${SHOTS}_mobile_dashboard.png`, sessionStorageShot => sessionStorageShot)

// 6. 汉堡抽屉仍正常（M1 回归）
assert(await evalJs(`document.querySelectorAll('button[aria-label="打开菜单"]').length === 1`, sessionId), '移动汉堡钮在位')

await send('Target.closeTarget', { targetId }).catch(() => {})
ws.close()
console.log(failures === 0 ? '\n全部通过 ✓' : `\n${failures} 项失败 ✗`)
process.exit(failures === 0 ? 0 : 1)
})().catch((e) => { console.error('FATAL', e?.message || e); process.exit(1) })
