// M5 设备模式走查（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5195（VITE_PROXY_TARGET=http://127.0.0.1:8014）+ backend @8014 已就绪；
//       Edge 以 --remote-debugging-port=9227 启动。
// 用法：node docs/archive/mobile/m5_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5195'
const API = { host: '127.0.0.1', port: 8014 }
const DEBUG_PORT = 9227
const SHOTS = 'docs/screenshots/m5'
mkdirSync('docs/screenshots', { recursive: true })

let failures = 0
const LOG = []
const ok = (m) => { LOG.push('  ok: ' + m); console.log('  ok:', m) }
const bad = (m) => { failures++; LOG.push('  FAIL: ' + m); console.log('  FAIL:', m) }
const assert = (cond, msg) => (cond ? ok(msg) : bad(msg))

/* ---------- CDP 底座（同 M1 模式） ---------- */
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
const T0 = Date.now()
const step = (m) => {
  const line = `[m5 ${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}\n`
  LOG.push(line)
  process.stderr.write('\n' + line)
}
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
async function apiLogin() {
  const { default: http } = await import('node:http')
  const body = JSON.stringify({ username: 'admin', password: 'admin123' })
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: API.host, port: API.port, path: '/api/auth/login', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } },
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
async function apiCall(method, path, token, body) {
  const { default: http } = await import('node:http')
  const payload = body ? JSON.stringify(body) : null
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: API.host, port: API.port, path, method,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...(payload ? { 'Content-Length': Buffer.byteLength(payload) } : {}) } },
      (res) => {
        let d = ''
        res.on('data', (c) => (d += c))
        res.on('end', () => resolve(d ? JSON.parse(d) : {}))
      },
    )
    req.on('error', reject)
    if (payload) req.end(payload); else req.end()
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

/* ---------- 数据准备（API 直造：发布表单 + 挂分享链接） ---------- */
const token = await apiLogin()
if (!token) { console.error('登录失败'); process.exit(1) }
step('admin 登录 ok')
let formId = null
{
  const list = await apiCall('GET', '/api/forms?q=' + encodeURIComponent('M5走查表单') + '&page_size=50', token)
  const hit = (list.items || []).find((f) => f.name === 'M5走查表单')
  if (hit) { formId = hit.id; step(`复用已有 M5走查表单 id=${formId}`) }
  else {
    const created = await apiCall('POST', '/api/forms', token, {
      name: 'M5走查表单',
      title: 'M5 走查 · 手机填表体验',
      description: 'M5 卡验收用临时表单',
      definition: {
        fields: [
          { id: 'sec1', type: 'section', label: '第一部分', visible: true },
          { id: 'name', type: 'text', label: '姓名', required: true },
          { id: 'email', type: 'email', label: '邮箱', required: false, config: {} },
          { id: 'phone', type: 'phone', label: '手机号', required: false, config: {} },
          { id: 'age', type: 'number', label: '年龄', required: false, config: {} },
          { id: 'gender', type: 'radio', label: '性别', config: { options: [{ value: 'm', label: '男' }, { value: 'f', label: '女' }] } },
          { id: 'comment', type: 'textarea', label: '留言', config: {} },
        ],
        layout: {},
      },
    })
    formId = created.id
    step(`创建 M5走查表单 id=${formId}`)
  }
  // 发布态表单无法重复 publish 拿新 token——走「分享管理」同款接口直接建分享链接（返回明文 token）
  const share = await apiCall('POST', `/api/forms/${formId}/share`, token, {})
  if (!share.token) throw new Error('创建分享链接未返回 token')
  globalThis.__shareToken = share.token
  step(`分享链接 token=${String(share.token).slice(0, 8)}…`)
}
const SHARE = globalThis.__shareToken

await nav(`${BASE}/`)
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)

/* ---------- A. FormFillPage 移动全流程 390×844 ---------- */
console.log('\n[A] FormFillPage 移动全流程 390×844]')
await setViewport(390, 844)
await nav(`${BASE}/#/form/${SHARE}`)
assert(await waitFor(`document.body.innerText.includes('M5 走查')`, sessionId, 15000), '填表页加载出表单标题')

// 单列布局红线：容器 max-w-[480px]
const fillW = await evalJs(`(() => {
  const el = [...document.querySelectorAll('div')].find(d => typeof d.className === 'string' && d.className.includes('max-md:max-w-[480px]'))
  return el ? el.getBoundingClientRect().width : -1
})()`, sessionId)
assert(fillW > 300 && fillW <= 390, `单列容器宽度 ${fillW}px ≤390`)

// 控件 ≥44px：text 输入框高度
const inputH = await evalJs(`(() => { const el = [...document.querySelectorAll('input')].find(i => i.type === 'text'); return el ? Math.round(el.getBoundingClientRect().height) : -1 })()`, sessionId)
assert(inputH >= 42, `文本输入框高度 ${inputH}px ≥44±2`)
// email 键盘映射
assert((await evalJs(`[...document.querySelectorAll('input')].some(i => i.type === 'email')`, sessionId)) === true, 'email 字段 type=email（唤起邮箱键盘）')
// tel 键盘映射
assert((await evalJs(`[...document.querySelectorAll('input')].some(i => i.type === 'tel')`, sessionId)) === true, 'phone 字段 type=tel（唤起电话键盘）')
// number 映射
assert((await evalJs(`[...document.querySelectorAll('input')].some(i => i.type === 'number')`, sessionId)) === true, 'number 字段 type=number')
// sticky 提交按钮
const sticky = await evalJs(`(() => {
  const btns = [...document.querySelectorAll('button')].filter(b => b.textContent.trim() === '提交')
  for (const b of btns) {
    let p = b.parentElement
    while (p) {
      const cs = getComputedStyle(p)
      if (cs.position === 'sticky') { const r = b.getBoundingClientRect(); return { sticky: true, w: r.width, vw: innerWidth } }
      p = p.parentElement
    }
  }
  return { sticky: false }
})()`, sessionId)
assert(sticky.sticky === true, '提交按钮处于 sticky 容器（贴底形态）')
assert(Math.abs(sticky.w - sticky.vw) < 60, `提交按钮近全宽 ${Math.round(sticky.w)}px / 视口 ${sticky.vw}px`)

// 校验拦截：空必填直接提交 → 报错且不跳成功态
await evalJs(`[...document.querySelectorAll('button')].find(b => b.textContent.trim() === '提交').click()`, sessionId)
await new Promise((r) => setTimeout(r, 600))
const hasErr = await evalJs(`!!document.querySelector('.text-\\\\[var\\\\(--danger\\\\)\\\\]') || document.body.innerText.includes('必填') || document.body.innerText.includes('不能为空')`, sessionId)
assert(hasErr, '空必填提交被校验拦截（出现错误提示）')
assert((await evalJs(`!document.body.innerText.includes('提交成功')`, sessionId)) === true, '校验失败不进入成功态')

// 填写并真实提交（走 vite 代理 → 后端落库）
await evalJs(`(() => {
  const setVal = (el, v) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    setter.call(el, v)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  }
  const nameI = [...document.querySelectorAll('input')].find(i => i.placeholder && i.placeholder.includes('姓名'))
  if (nameI) setVal(nameI, 'M5测试员')
  // 邮箱留空：后端 email 正则存量 bug（r"\s" 双写）会拒一切正常邮箱，见卡 comment
  const radioM = [...document.querySelectorAll('label')].find(l => l.textContent.trim() === '男')
  if (radioM) radioM.click()
  return 'filled'
})()`, sessionId)
await new Promise((r) => setTimeout(r, 400))
await evalJs(`[...document.querySelectorAll('button')].find(b => b.textContent.trim() === '提交').click()`, sessionId)
assert(await waitFor(`document.body.innerText.includes('提交成功')`, sessionId, 12000), '填写后提交进入成功态')
await shot(`${SHOTS}_mobile_fill_success.png`, sessionId)

/* ---------- B. FormsPage 移动形态 ---------- */
console.log('\n[B] FormsPage 移动形态 390×844]')
await nav(`${BASE}/#/forms`)
step('已导航 #/forms，等列表渲染')
assert(await waitFor(`location.hash.startsWith('#/forms')`, sessionId, 8000), '收集列表路由就绪')
// 等数据加载完成：卡片出现或空态出现（API 返回后 loading 才 false）
const listReady = await waitFor(
  `[...document.querySelectorAll('button')].filter(b => typeof b.className === 'string' && b.className.includes('min-h-[88px]')).length > 0 || document.body.innerText.includes('还没有表单')`,
  sessionId, 12000,
)
step(`列表加载 ${listReady ? 'ok' : '超时'}，探测卡片`)
step('probe: ' + String(await evalJs(`(() => {
  const cards = [...document.querySelectorAll('button')].filter(b => typeof b.className === 'string' && b.className.includes('min-h-[88px]')).length
  const rows = document.querySelectorAll('.group.flex.items-center').length
  const empty = document.body.innerText.includes('还没有表单')
  const err = [...document.querySelectorAll('div')].filter(d => d.className && String(d.className).includes('red-500')).length
  const load = document.body.innerText.includes('加载失败')
  return JSON.stringify({ cards, rows, empty, err, load, hash: location.hash })
})()`, sessionId)))
// 表单卡网格（手机分支 button 卡片）
const cardN = await evalJs(`[...document.querySelectorAll('button')].filter(b => typeof b.className === 'string' && b.className.includes('min-h-[88px]')).length`, sessionId)
assert(cardN >= 1, `表单卡网格渲染（${cardN} 张卡）`)
// 点卡弹 ActionSheet
const clicked = await evalJs(`(() => {
  const b = [...document.querySelectorAll('button')].find(x => typeof x.className === 'string' && x.className.includes('min-h-[88px]'))
  if (!b) return false
  b.click()
  return true
})()`, sessionId)
if (!clicked) throw new Error('未找到可点击的表单卡')
await new Promise((r) => setTimeout(r, 500))
const sheetSel = `document.querySelector('.ds-sheet-in')`
assert(await evalJs(`!!${sheetSel}`, sessionId), '点卡片弹出 ActionSheet')
const sheetTxt = await evalJs(`${sheetSel}.innerText`, sessionId)
assert(sheetTxt.includes('编辑') && sheetTxt.includes('查看回复'), 'ActionSheet 含编辑/查看回复动作')
await shot(`${SHOTS}_mobile_forms_actionsheet.png`, sessionId)
// 关闭 sheet（Esc）
await evalJs(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`, sessionId)
await new Promise((r) => setTimeout(r, 400))
assert(await evalJs(`!document.querySelector('.ds-sheet-in')`, sessionId), 'Esc 关闭 ActionSheet')

/* ---------- C. Modal 双形态（新建表单弹窗） ---------- */
console.log('\n[C] Modal 双形态]')
// 手机：贴底 sheet 形态
await evalJs(`[...document.querySelectorAll('button')].find(b => b.textContent.includes('新建')).click()`, sessionId)
await new Promise((r) => setTimeout(r, 500))
const mMobile = await evalJs(`(() => {
  const d = document.querySelector('div[role="dialog"][aria-modal="true"]')
  if (!d) return null
  const r = d.getBoundingClientRect()
  const cs = getComputedStyle(d)
  return { top: r.top, bottom: r.bottom, vh: innerHeight, width: r.width, vw: innerWidth, radiusTop: cs.borderTopLeftRadius, radiusBottom: cs.borderBottomLeftRadius }
})()`, sessionId)
assert(mMobile !== null, '手机视口弹出 Modal')
assert(mMobile && Math.abs(mMobile.bottom - mMobile.vh) < 4, `Modal 贴底（bottom=${Math.round(mMobile.bottom)} ≈ vh=${mMobile.vh}）`)
assert(mMobile && mMobile.radiusTop !== '0px' && mMobile.radiusBottom === '0px', `顶部圆角 ${mMobile.radiusTop} / 底部直角`)
assert(mMobile && Math.abs(mMobile.width - mMobile.vw) < 4, `全宽 ${Math.round(mMobile.width)}px`)
await shot(`${SHOTS}_mobile_modal_sheet.png`, sessionId)
// 下滑关闭手势（触摸拖拽 >56px）
const dragFrom = await evalJs(`(() => {
  const d = document.querySelector('div[role="dialog"][aria-modal="true"]')
  const g = d.querySelector('.md\\\\:hidden') || d.firstElementChild
  const r = (g || d).getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
})()`, sessionId)
await send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: Math.round(dragFrom.x), y: Math.round(dragFrom.y), id: 1 }] }, sessionId)
for (let i = 1; i <= 6; i++)
  await send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: Math.round(dragFrom.x), y: Math.round(dragFrom.y + i * 18), id: 1 }] }, sessionId)
await send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] }, sessionId)
await new Promise((r) => setTimeout(r, 600))
assert(await evalJs(`!document.querySelector('div[role="dialog"][aria-modal="true"]')`, sessionId), '下滑手势关闭 Modal')

// 桌面 1280×800：居中定宽形态
await setViewport(1280, 800)
await nav(`${BASE}/#/forms`)
await waitFor(`document.body.children.length > 1`, sessionId, 8000)
await new Promise((r) => setTimeout(r, 800))
await evalJs(`(() => { const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('新建表单') && !x.closest('[role="dialog"]')); if (!b) return false; b.click(); return true })()`, sessionId)
await new Promise((r) => setTimeout(r, 300))
await evalJs(`(() => { const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('新建表单') && !x.closest('[role="dialog"]')); if (b) b.click(); return 'ok' })()`, sessionId)
await new Promise((r) => setTimeout(r, 500))
const mDesk = await evalJs(`(() => {
  const d = document.querySelector('div[role="dialog"][aria-modal="true"]')
  if (!d) return null
  const r = d.getBoundingClientRect()
  const cs = getComputedStyle(d)
  return { cx: r.x + r.width / 2, cy: r.y + r.height / 2, vw: innerWidth, vh: innerHeight, radius: cs.borderTopLeftRadius, width: r.width, top: r.top, bottom: r.bottom }
})()`, sessionId)
assert(mDesk !== null, '桌面视口弹出 Modal')
assert(mDesk && Math.abs(mDesk.cx - mDesk.vw / 2) < 30 && Math.abs(mDesk.cy - mDesk.vh / 2) < 80, '桌面 Modal 居中')
assert(mDesk && mDesk.radius === '20px' && mDesk.top > 40 && mDesk.bottom < mDesk.vh - 20, `桌面圆角 ${mDesk.radius}（=--radius-xl，与 main 渲染一致）、非贴底（top=${Math.round(mDesk.top)}）`)
await shot(`${SHOTS}_desktop_modal_centered.png`, sessionId)
await evalJs(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`, sessionId)

/* ---------- D. LoginPage 移动微调 ---------- */
console.log('\n[D] LoginPage 390×844]')
await setViewport(390, 844)
await evalJs(`localStorage.removeItem('datasail_token'); localStorage.removeItem('datasail_me'); 'cleared'`, sessionId)
await nav(`${BASE}/#/login`)
assert(await waitFor(`!!document.querySelector('form')`, sessionId, 8000), '登录页渲染')
const loginChk = await evalJs(`(() => {
  const inputs = [...document.querySelectorAll('input')]
  const small = inputs.filter(i => parseFloat(getComputedStyle(i).fontSize) < 15.9)
  const card = document.querySelector('.ds-glass')
  const r = card ? card.getBoundingClientRect() : null
  return { n: inputs.length, smallFont: small.length, cardWidth: r ? Math.round(r.width) : -1, vw: innerWidth }
})()`, sessionId)
assert(loginChk.n >= 2, `登录输入框 ${loginChk.n} 个`)
assert(loginChk.smallFont === 0, '全部输入框字号 ≥16px（防 iOS 缩放）')
assert(loginChk.cardWidth <= loginChk.vw, `登录卡片宽 ${loginChk.cardWidth}px 不超视口`)
await shot(`${SHOTS}_mobile_login.png`, sessionId)

/* ---------- E. NotificationCenter 窄屏全宽 ---------- */
console.log('\n[E] NotificationCenter 390×844]')
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)
await nav(`${BASE}/#/dashboard`)
await waitFor(`document.body.children.length > 1`, sessionId, 10000)
await evalJs(`document.querySelector('[data-testid="notification-bell"]').click()`, sessionId)
await new Promise((r) => setTimeout(r, 600))
const drawerChk = await evalJs(`(() => {
  const d = document.querySelector('[data-testid="notification-drawer"] > div')
  if (!d) return null
  const r = d.getBoundingClientRect()
  return { left: Math.round(r.left), width: Math.round(r.width), vw: innerWidth }
})()`, sessionId)
assert(drawerChk !== null, '通知抽屉打开')
assert(drawerChk && drawerChk.left <= 2, `窄屏全宽（left=${drawerChk.left}）`)
assert(drawerChk && Math.abs(drawerChk.width - drawerChk.vw) < 4, `抽屉宽 ${drawerChk.width}px ≈ 视口 ${drawerChk.vw}px`)
await shot(`${SHOTS}_mobile_notif_fullwidth.png`, sessionId)
await evalJs(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`, sessionId)

await send('Target.closeTarget', { targetId }).catch(() => {})
ws.close()
console.log(failures === 0 ? '\n全部通过 ✓' : `\n${failures} 项失败 ✗`)
try { writeFileSync(new URL('m5_last_run.log', import.meta.url), LOG.join('') + (failures === 0 ? '\n全部通过 ✓\n' : `\n${failures} 项失败 ✗\n`)) } catch {}
process.exit(failures === 0 ? 0 : 1)
})().catch((e) => {
  console.error('FATAL', e?.message || e)
  try { writeFileSync(new URL('m5_last_run.log', import.meta.url), LOG.join('') + '\nFATAL ' + (e?.message || e) + '\n') } catch {}
  process.exit(1)
})
