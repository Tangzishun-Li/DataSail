// INTEG-M 全站走查：六分支合并后 main 冒烟（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5213（main 合并树）+ backend @8000 已就绪；Edge 以 --remote-debugging-port=9228 启动。
// 用法：node docs/archive/mobile/integ_m_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5213'
const DEBUG_PORT = 9228
const SHOTS = 'docs/screenshots/integ_m'
mkdirSync('docs/screenshots', { recursive: true })

let failures = 0
let passes = 0
const ok = (m) => { passes++; console.log('  ok:', m) }
const bad = (m) => { failures++; console.log('  FAIL:', m) }
const assert = (cond, msg) => (cond ? ok(msg) : bad(msg))

/* ---------- CDP 底座（与 m2/m5 走查同款） ---------- */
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
const step = (m) => process.stderr.write(`\n[integ ${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}\n`)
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
  process.stderr.write(`[integ] waitFor 超时: ${label}\n`)
  return false
}
async function shot(path_, sessionId) {
  try {
    const s = await send('Page.captureScreenshot', { format: 'png' }, sessionId)
    writeFileSync(path_, Buffer.from(s.data, 'base64'))
    ok(`截图 ${path_}`)
  } catch (e) {
    bad(`截图失败 ${path_}: ${String(e.message).slice(0, 80)}`)
  }
}

/* ---------- 登录 / API ---------- */
async function apiLogin() {
  const { default: http } = await import('node:http')
  const body = JSON.stringify({ username: 'admin', password: 'admin123' })
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: '127.0.0.1', port: 8000, path: '/api/auth/login', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } },
      (res) => { let d = ''; res.on('data', (c) => (d += c)); res.on('end', () => resolve(JSON.parse(d).access_token)) },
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
      { host: '127.0.0.1', port: 8000, path, method, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...(payload ? { 'Content-Length': Buffer.byteLength(payload) } : {}) } },
      (res) => { let d = ''; res.on('data', (c) => (d += c)); res.on('end', () => { try { resolve(JSON.parse(d)) } catch { resolve(d) } }) },
    )
    req.on('error', reject)
    if (payload) req.end(payload); else req.end()
  })
}
async function setAuth(sessionId, tok) {
  await evalJs(`
    localStorage.setItem('datasail_token', ${JSON.stringify(tok)});
    localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
    'set'`, sessionId)
}

;(async () => {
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
    locationHref = url
    await send('Page.navigate', { url }, sessionId)
    // 就绪 = 无骨架屏 且 正文有内容；再留数据加载沉降时间
    await waitFor(`!document.querySelector('[data-testid="skeleton"]') && !!document.body && document.body.innerText.length > 30`, sessionId, 20000, url)
    await new Promise((r) => setTimeout(r, 900))
  }
  const noHScroll = `document.documentElement.scrollWidth <= window.innerWidth + 1 && document.body.scrollWidth <= window.innerWidth + 1`
  const hamburgerVisible = `(() => { const b = document.querySelector('[aria-label="打开菜单"]'); return !!b && b.offsetParent !== null })()`

  /* ---------- 数据准备 ---------- */
  const token = await apiLogin()
  if (!token) { console.error('登录失败'); process.exit(1) }
  authToken = token
  step('admin 登录 ok')
  let formId = null
  {
    const list = await apiCall('GET', '/api/forms?q=' + encodeURIComponent('M5走查表单') + '&page_size=50', token)
    const hit = (list.items || []).find((f) => f.name === 'M5走查表单')
    if (hit) { formId = hit.id; step(`复用 M5走查表单 id=${formId}`) }
    else {
      const created = await apiCall('POST', '/api/forms', token, {
        name: 'M5走查表单',
        title: 'M5 走查 · 手机填表体验',
        description: 'INTEG-M 冒烟用临时表单',
        definition: {
          fields: [
            { id: 'name', type: 'text', label: '姓名', required: true },
            { id: 'email', type: 'email', label: '邮箱', required: false, config: {} },
            { id: 'phone', type: 'phone', label: '手机号', required: false, config: {} },
          ],
          layout: {},
        },
      })
      formId = created.id
      step(`创建 M5走查表单 id=${formId}`)
    }
    const share = await apiCall('POST', `/api/forms/${formId}/share`, token, {})
    if (!share.token) throw new Error('创建分享链接未返回 token')
    // 走查表单可能停留在 draft（M5 卡收尾态）——发布保证提交链路可走
    await apiCall('POST', `/api/forms/${formId}/publish`, token, {})
    globalThis.__shareToken = share.token
  }
  const SHARE = globalThis.__shareToken

  await nav(`${BASE}/`)
  await setAuth(sessionId, token)

  /* ---------- A. 桌面回归 1280×800 ---------- */
  console.log('\n[A] 桌面回归 1280×800]')
  await setViewport(1280, 800)
  assert(await evalJs(`!(${hamburgerVisible})`, sessionId), '桌面无汉堡钮（移动壳未泄漏）')

  const DESKTOP_ROUTES = [
    ['dashboard', '工作台'], ['flows', '流程'], ['datasources', '数据源'], ['files', '文件'],
    ['apikeys', 'API'], ['schedules', '定时'], ['forms', '收集'], ['monitor', '监控'],
    ['docs', '文档'], ['iron-docs', '铁律'],
  ]
  let deskNoScroll = 0
  for (const [route, kw] of DESKTOP_ROUTES) {
    await nav(`${BASE}/#/${route}`)
    const good = await evalJs(`(${noHScroll}) && document.body.innerText.includes(${JSON.stringify(kw)})`, sessionId)
    if (good) deskNoScroll++
    else bad(`桌面 #/${route} 渲染异常或横向滚动`)
  }
  assert(deskNoScroll === 10, `桌面 10 个 NAV 页全部渲染且无横向滚动（${deskNoScroll}/10）`)
  await nav(`${BASE}/#/schedules`)
  assert(await waitFor(`document.querySelectorAll('table.tbl').length >= 1`, sessionId, 15000), '桌面调度页表格形态在位')
  await shot(`${SHOTS}_desktop_schedules.png`, sessionId)

  /* ---------- B. 移动全站 390×844：10 NAV 页 ---------- */
  console.log('\n[B] 移动 390×844 全 NAV 走查]')
  await setViewport(390, 844)
  const MOBILE_ROUTES = [
    ['dashboard', '工作台'], ['flows', '新建'], ['datasources', '数据源'], ['files', '文件'],
    ['apikeys', 'API'], ['schedules', '定时'], ['forms', '收集'], ['monitor', '监控'],
    ['docs', '文档'], ['iron-docs', '铁律'],
  ]
  let mobNoScroll = 0
  for (const [route, kw] of MOBILE_ROUTES) {
    await nav(`${BASE}/#/${route}`)
    const good = await evalJs(`(${noHScroll}) && document.body.innerText.includes(${JSON.stringify(kw)})`, sessionId)
    if (good) mobNoScroll++
    else bad(`移动 #/${route} 渲染异常或横向滚动`)
  }
  assert(mobNoScroll === 10, `移动 10 个 NAV 页全部渲染且无横向滚动（${mobNoScroll}/10）`)

  // 抽屉导航（M1 壳 × 全量 NAV）；连续 10 次 SPA 路由跳转后给壳一次重渲染机会（waitFor 重试）
  assert(await waitFor(hamburgerVisible, sessionId, 8000, '汉堡钮可见'), '移动端汉堡钮可见')
  await evalJs(`document.querySelector('[aria-label="打开菜单"]')?.click()`, sessionId)
  await new Promise((r) => setTimeout(r, 600))
  const drawerText = await evalJs(`(() => { const d = document.querySelector('[aria-label="站内导航"]'); return d ? d.innerText : '' })()`, sessionId)
  const navLabels = ['工作台', '流程', '数据源', '文件资产', 'API Key', '定时任务', '收集', '监控', '文档', '铁律']
  const missing = navLabels.filter((l) => !drawerText.includes(l))
  assert(drawerText.length > 0 && missing.length === 0, `抽屉含全量 10 NAV${missing.length ? '，缺: ' + missing.join('/') : ''}`)
  assert(drawerText.includes('设置') && (drawerText.includes('登出') || drawerText.includes('退出')), '抽屉含设置/登出')
  await shot(`${SHOTS}_mobile_drawer.png`, sessionId)
  // 抽屉内点「监控」→ 路由跳转 + 抽屉收起
  await evalJs(`(() => { const d = document.querySelector('[aria-label="站内导航"]'); const a = [...d.querySelectorAll('a')].find(x => x.innerText.includes('监控')); if (a) a.click(); return !!a })()`, sessionId)
  await new Promise((r) => setTimeout(r, 1200))
  assert(await evalJs(`location.hash.startsWith('#/monitor')`, sessionId), '抽屉导航跳转到 #/monitor')
  assert(await evalJs(`(() => { const d = document.querySelector('[aria-label="站内导航"]'); return !d || d.offsetParent === null })()`, sessionId), '路由跳转后抽屉自动收起')

  await nav(`${BASE}/#/flows`)
  await shot(`${SHOTS}_mobile_flows.png`, sessionId)
  await nav(`${BASE}/#/files`)
  const fileCards = await evalJs(`document.querySelectorAll('[data-testid^="file-card-"]').length`, sessionId).catch(() => -1)
  step(`FilesPage 卡片探测 data-testid=file-card × ${fileCards}`)
  await shot(`${SHOTS}_mobile_files.png`, sessionId)
  await nav(`${BASE}/#/monitor`)
  await shot(`${SHOTS}_mobile_monitor.png`, sessionId)
  await nav(`${BASE}/#/forms`)
  const formCards = await evalJs(`[...document.querySelectorAll('button')].filter(b => typeof b.className === 'string' && b.className.includes('min-h-[88px]')).length`, sessionId)
  const formsEmpty = await evalJs(`document.body.innerText.includes('还没有表单')`, sessionId)
  assert(formCards >= 1 || formsEmpty, `收集页卡片网格渲染（${formCards} 张卡${formCards === 0 && formsEmpty ? '，空态在位' : ''}）`)

  /* ---------- C. 编辑器引导页（M1 × 表单域接线） ---------- */
  console.log('\n[C] 编辑器引导页 390×844]')
  await nav(`${BASE}/#/forms/${formId}/edit`)
  assert(await waitFor(`document.body.innerText.includes('拖拽画布暂不支持在手机上操作')`, sessionId, 15000), 'FormEditor 手机出引导页')
  assert(await evalJs(noHScroll, sessionId), '引导页无横向滚动')
  await shot(`${SHOTS}_mobile_editor_guide.png`, sessionId)

  /* ---------- D. FormFillPage 移动全流程 ---------- */
  console.log('\n[D] FormFillPage 390×844 全流程]')
  await nav(`${BASE}/#/form/${SHARE}`)
  assert(await waitFor(`document.body.innerText.includes('M5 走查')`, sessionId, 15000), '填表页加载出表单标题')
  const fillW = await evalJs(`(() => {
    const el = [...document.querySelectorAll('div')].find(d => typeof d.className === 'string' && d.className.includes('max-md:max-w-[480px]'))
    return el ? el.getBoundingClientRect().width : -1
  })()`, sessionId)
  assert(fillW > 300 && fillW <= 391, `单列容器宽度 ${Math.round(fillW)}px ≤390`)
  const inputH = await evalJs(`(() => { const el = [...document.querySelectorAll('input')].find(i => i.type === 'text'); return el ? Math.round(el.getBoundingClientRect().height) : -1 })()`, sessionId)
  assert(inputH >= 42, `文本输入框高度 ${inputH}px ≥44±2`)
  assert(await evalJs(`[...document.querySelectorAll('input')].some(i => i.type === 'email')`, sessionId), 'email 字段 type=email')
  assert(await evalJs(`[...document.querySelectorAll('input')].some(i => i.type === 'tel')`, sessionId), 'phone 字段 type=tel')
  const sticky = await evalJs(`(() => {
    const btns = [...document.querySelectorAll('button')].filter(b => b.textContent.trim() === '提交')
    for (const b of btns) {
      let p = b.parentElement
      while (p) {
        if (getComputedStyle(p).position === 'sticky') { const r = b.getBoundingClientRect(); return { sticky: true, w: r.width, vw: innerWidth } }
        p = p.parentElement
      }
    }
    return { sticky: false }
  })()`, sessionId)
  assert(sticky.sticky === true && Math.abs(sticky.w - sticky.vw) < 60, `提交按钮 sticky 近全宽 ${Math.round(sticky.w)}px`)
  // 空必填拦截
  await evalJs(`[...document.querySelectorAll('button')].find(b => b.textContent.trim() === '提交').click()`, sessionId)
  await new Promise((r) => setTimeout(r, 700))
  const hasErr = await evalJs(`document.body.innerText.includes('必填') || document.body.innerText.includes('不能为空') || document.body.innerText.includes('请填写')`, sessionId)
  assert(hasErr, '空必填提交被校验拦截')
  assert((await evalJs(`!document.body.innerText.includes('提交成功')`, sessionId)) === true, '校验失败不进入成功态')
  // 填写并真实提交
  await evalJs(`(() => {
    const setVal = (el, v) => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
      setter.call(el, v)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    const nameI = [...document.querySelectorAll('input')].find(i => i.type === 'text')
    if (nameI) setVal(nameI, 'INTEG测试员')
    return 'filled'
  })()`, sessionId)
  await new Promise((r) => setTimeout(r, 400))
  await evalJs(`[...document.querySelectorAll('button')].find(b => b.textContent.trim() === '提交').click()`, sessionId)
  assert(await waitFor(`document.body.innerText.includes('提交成功')`, sessionId, 12000), '填写后提交进入成功态（真实落库）')
  await shot(`${SHOTS}_mobile_fill_success.png`, sessionId)

  /* ---------- E. 登录页移动形态 ---------- */
  console.log('\n[E] 登录页 390×844]')
  await evalJs(`localStorage.removeItem('datasail_token'); localStorage.removeItem('datasail_me'); 'cleared'`, sessionId)
  await nav(`${BASE}/#/login`)
  assert(await waitFor(`document.querySelectorAll('input').length >= 1`, sessionId, 15000), '登录页渲染')
  const fs = await evalJs(`(() => { const el = document.querySelector('input'); return el ? getComputedStyle(el).fontSize : '' })()`, sessionId)
  assert(fs === '16px', `登录输入框字号 ${fs}（16px 防缩放）`)
  assert(await evalJs(noHScroll, sessionId), '登录页无横向滚动')
  await shot(`${SHOTS}_mobile_login.png`, sessionId)

  /* ---------- 总结 ---------- */
  console.log(`\n========== INTEG-M 走查总结: ${passes} 通过 / ${failures} 失败 ==========`)
  ws.close()
  process.exit(failures > 0 ? 1 : 0)
})().catch((e) => { console.error('FATAL:', e); process.exit(2) })
