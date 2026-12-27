// M1 设备模式走查（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5199 + backend @8000 已就绪；Edge 以 --remote-debugging-port=9223 启动。
// 用法：node docs/archive/mobile/m1_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'

const BASE = 'http://127.0.0.1:5199'
const DEBUG_PORT = 9225
const SHOTS = 'docs/screenshots/m1'
mkdirSync('docs/screenshots', { recursive: true })

let failures = 0
const ok = (m) => console.log('  ok:', m)
const bad = (m) => { failures++; console.log('  FAIL:', m) }
const assert = (cond, msg) => (cond ? ok(msg) : bad(msg))

/* ---------- CDP 底座 ---------- */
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
const step = (m) => process.stderr.write(`\n[m1 ${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}\n`)
const T0 = Date.now()
/* 响应路由：CDP 回包按 id 分发（含事件透传给 nav 的 loadEventFired 监听） */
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
    // 单命令 12s 看门狗：CDP 不回包时快速失败而非永久挂起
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
  // 后端「AI 未配置」等全局 toast 会遮挡截图主体——截图前点掉所有 toast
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
const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
await send('Page.enable', {}, sessionId)

async function setViewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: w < 500 }, sessionId)
  await send('Emulation.setTouchEmulationEnabled', { enabled: w < 500, maxTouchPoints: 5 }, sessionId)
}
async function nav(url) {
  step(`nav → ${url}`)
  /* HashRouter：同路径仅 hash 变化 = 同文档导航，loadEventFired 不触发——
     此时立即返回让断言自行等待；跨文档才等 body 就绪 */
  const u = new URL(url)
  const before = await evalJs('location.origin + location.pathname + location.search', sessionId).catch(() => '')
  const sameDoc = before === u.origin + u.pathname + u.search
  await send('Page.navigate', { url }, sessionId)
  if (!sameDoc) {
    await waitFor(`location.href.indexOf(${JSON.stringify(u.origin + u.pathname)}) === 0 && !!document.body && document.body.children.length > 0`, sessionId, 20000)
  }
  await new Promise((r) => setTimeout(r, sameDoc ? 450 : 700))
}

const token = await apiLogin()
if (!token) { console.error('登录失败'); process.exit(1) }
step(`登录 ok（token ${token.length} 字符）`)
await nav(`${BASE}/`)
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)

/* ---------- 桌面回归 1280×800 ---------- */
console.log('[desktop 1280×800]')
await setViewport(1280, 800)
await nav(`${BASE}/#/flows`)
assert((await evalJs(`!!document.querySelector('button[aria-label="打开菜单"]')`, sessionId)) === false, '桌面无汉堡钮')
assert(await evalJs(`[...document.querySelectorAll('header a')].some(a => a.textContent.trim() === '工作台')`, sessionId) === true, '桌面顶栏 tab 导航在位')

await nav(`${BASE}/#/flows/1`)
assert(await waitFor(`document.querySelectorAll('.react-flow__node').length >= 5`, sessionId, 45000), '桌面编辑器画布节点渲染 ≥5')
const dNodes = await evalJs(`document.querySelectorAll('.react-flow__node').length`, sessionId)
console.log(`    （桌面画布节点数：${dNodes}）`)

await nav(`${BASE}/#/forms/1/edit`)
// 真渲染校验：设计器画布出现字段卡片（而非 404「资源不存在」或引导页）
assert(await waitFor(`!document.body.innerText.includes('资源不存在') && !document.body.innerText.includes('编辑请在电脑上进行')`, sessionId, 10000), '桌面表单设计器真实渲染（非 404/引导页）')
assert(await evalJs(`document.body.innerText.includes('姓名') || document.body.innerText.includes('字段')`, sessionId), '设计器含字段内容')
await nav(`${BASE}/#/flows/1`)
assert(await waitFor(`document.querySelectorAll('.react-flow__node').length >= 5`, sessionId, 20000), '桌面流程编辑器画布就绪')
await shot(`${SHOTS}_desktop_editor.png`, sessionId)

/* ---------- 移动走查 390×844 ---------- */
console.log('[mobile 390×844]')
await setViewport(390, 844)

// 1. 列表页汉堡钮
await nav(`${BASE}/#/flows`)
assert(await waitFor(`document.querySelectorAll('button[aria-label="打开菜单"]').length === 1`, sessionId), '移动端汉堡钮出现')

// 2. 打开抽屉 + 全量项断言
await evalJs(`document.querySelector('button[aria-label="打开菜单"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 500))
const drawerTxt = async (label) =>
  evalJs(`(() => {
    const nav = document.querySelector('nav[aria-label="站内导航"]')
    if (!nav) return -1
    let n = 0
    nav.querySelectorAll('a,button').forEach(el => { if (el.textContent.replace(/\\s+/g, '').includes(${JSON.stringify(label)})) n++ })
    return n
  })()`, sessionId)
for (const label of ['工作台', '流程', '数据源', '文件资产', 'APIKey', '定时任务', '收集', '监控', '文档', '铁律'])
  assert((await drawerTxt(label)) === 1, `抽屉含「${label}」×1`)
for (const label of ['用户管理', '审计日志', 'SSO配置'])
  assert((await drawerTxt(label)) === 1, `抽屉管理员项「${label}」×1（不重复）`)
assert((await drawerTxt('退出登录')) === 1, '抽屉含退出登录')
await shot(`${SHOTS}_mobile_drawer.png`, sessionId)

// 3. 点「收集」→ 路由跳转 + 抽屉自动收起
await evalJs(`[...document.querySelectorAll('nav a')].find(a => a.getAttribute('href') === '#/forms').click()`, sessionId)
assert(await waitFor(`location.hash.startsWith('#/forms')`, sessionId, 8000), '路由跳转到收集列表')
const txInfo = await evalJs(`(() => {
  const cs = getComputedStyle(document.querySelector('nav[aria-label="站内导航"]'))
  return { transform: cs.transform, translate: cs.translate }
})()`, sessionId)
const collapsedTx = String(txInfo.transform).includes('-280') || String(txInfo.translate).includes('-')
assert(collapsedTx, `抽屉收起（translate=${JSON.stringify(txInfo.translate)} transform=${txInfo.transform.slice(0, 24)}…）`)

// 4. 表单设计器 → 引导页
await nav(`${BASE}/#/forms/1/edit`)
assert(await waitFor(`document.body.innerText.includes('编辑请在电脑上进行')`, sessionId, 8000), '表单编辑器手机出引导页')
assert(await evalJs(`!!document.querySelector('button.btn-primary')`, sessionId), '引导页有返回按钮')
await shot(`${SHOTS}_mobile_form_guide.png`, sessionId)

// 5. 流程编辑器 → 只读阅览模式（提示 chip 渲染后 3.5s 自动消失——先抢测 chip）
await nav(`${BASE}/#/flows/1`)
assert(await waitFor(`document.body.innerText.includes('双指缩放 · 拖动平移 · 点节点看详情')`, sessionId, 30000), '阅览提示 chip 出现')
assert(await waitFor(`document.querySelectorAll('.react-flow__node').length >= 5`, sessionId, 45000), '只读画布渲染节点 ≥5')
assert(await evalJs(`document.body.innerText.includes('M1走查演示流程')`, sessionId), '顶栏显示流程名')
await shot(`${SHOTS}_mobile_flow_viewer.png`, sessionId)

// 6. 结构级断言：无任何编辑入口文案
for (const t of ['属性', '试运行', '添加节点', '组件面板']) {
  const n = await evalJs(`document.querySelectorAll('.react-flow + * , .react-flow').length ? document.body.innerText.split('${t}').length - 1 : -1`, sessionId)
  assert(n === 0, `只读页无「${t}」入口文案`)
}

// 7. 节点点击 → 只读详情抽屉（真实鼠标事件）
const nodeBox = await evalJs(`(() => {
  const el = document.querySelectorAll('.react-flow__node')[1]
  const r = el.getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
})()`, sessionId)
await click(nodeBox.x, nodeBox.y, sessionId)
await new Promise((r) => setTimeout(r, 500))
assert(await evalJs(`!!document.querySelector('div[role="dialog"]')`, sessionId), '点节点出只读详情抽屉')
assert(await evalJs(`document.querySelector('div[role="dialog"]').innerText.includes('sql')`, sessionId), '详情含配置字段键与类型信息')
assert(await evalJs(`document.querySelector('div[role="dialog"]').innerText.length > 30`, sessionId), '详情含字段列表内容')
await shot(`${SHOTS}_mobile_node_sheet.png`, sessionId)

// 8. 遮罩关闭
await click(195, 200, sessionId)
await new Promise((r) => setTimeout(r, 400))
assert(await evalJs(`!document.querySelector('div[role="dialog"]')`, sessionId), '遮罩关闭详情抽屉')

// 9. 节点不可拖动（只读红线：真实拖拽手势；画布随 panOnDrag 平移属预期阅览行为）
const b4 = await evalJs(`(() => {
  const vp = document.querySelector('.react-flow__viewport').getBoundingClientRect()
  const r = document.querySelectorAll('.react-flow__node')[0].getBoundingClientRect()
  return { x: r.x - vp.x, y: r.y - vp.y, vpx: vp.x, vpy: vp.y }
})()`, sessionId)
const cx = b4.vpx + b4.x + 40, cy = b4.vpy + b4.y + 15
await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: Math.round(cx), y: Math.round(cy), button: 'left', buttons: 1, clickCount: 1 }, sessionId)
for (let i = 1; i <= 10; i++)
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: Math.round(cx + i * 12), y: Math.round(cy + i * 9), button: 'left', buttons: 1 }, sessionId)
await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: Math.round(cx + 120), y: Math.round(cy + 90), button: 'left', buttons: 0, clickCount: 1 }, sessionId)
await new Promise((r) => setTimeout(r, 500))
const aft = await evalJs(`(() => {
  const vp = document.querySelector('.react-flow__viewport').getBoundingClientRect()
  const r = document.querySelectorAll('.react-flow__node')[0].getBoundingClientRect()
  return { x: r.x - vp.x, y: r.y - vp.y, vpx: vp.x, vpy: vp.y }
})()`, sessionId)
const dx = Math.abs(aft.x - b4.x), dy = Math.abs(aft.y - b4.y)
const panX = Math.abs(aft.vpx - b4.vpx), panY = Math.abs(aft.vpy - b4.vpy)
assert(dx < 6 && dy < 6, `节点相对画布不可拖动（Δ=${dx.toFixed(1)},${dy.toFixed(1)}）`)
assert(panX + panY > 40, `拖拽平移画布生效（pan=${panX.toFixed(0)},${panY.toFixed(0)}）`)

await send('Target.closeTarget', { targetId }).catch(() => {})
ws.close()
console.log(failures === 0 ? '\n全部通过 ✓' : `\n${failures} 项失败 ✗`)
process.exit(failures === 0 ? 0 : 1)
})().catch((e) => { console.error('FATAL', e?.message || e); process.exit(1) })

