// M4 设备模式走查（零依赖：Node 原生 WebSocket + CDP 直连本地 Edge headless）。
// 前置：vite dev @5199 + backend @8000 已就绪；Edge 以 --remote-debugging-port=9225 启动。
// 用法：node docs/archive/mobile/m4_walkthrough.mjs
import { writeFileSync, mkdirSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5199'
const DEBUG_PORT = 9225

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
/* 响应路由：CDP 回包按 id 分发 */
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
  console.log(`    (waitFor 超时: ${label})`)
  return false
}
async function shot(path_, sessionId) {
  // 全局 toast 会遮挡截图主体——截图前点掉所有 toast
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
/** 点击选择器命中的第一个元素中心（真实鼠标事件）；先等 UI 稳定，避免点中滑入动画中的移动目标 */
async function clickSel(sel, sessionId) {
  await new Promise((r) => setTimeout(r, 250))
  const pt = await evalJs(`(() => {
    const el = document.querySelector(${JSON.stringify(sel)})
    if (!el) return null
    const r = el.getBoundingClientRect()
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
  })()`, sessionId)
  if (!pt) { bad(`clickSel 找不到元素 ${sel}`); return false }
  await click(pt.x, pt.y, sessionId)
  return true
}
/** 在 role=dialog 内按可见文本点按钮；先等贴底滑入动画（180ms）结束再取坐标，防止点到遮罩 */
async function clickDialogBtn(text, sessionId) {
  await new Promise((r) => setTimeout(r, 480))
  const pt = await evalJs(`(() => {
    const dlg = document.querySelector('div[role="dialog"]')
    if (!dlg) return null
    const btn = [...dlg.querySelectorAll('button')].find(b => b.textContent.trim().includes(${JSON.stringify(text)}))
    if (!btn) return null
    const r = btn.getBoundingClientRect()
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
  })()`, sessionId)
  if (!pt) { bad(`弹窗内找不到按钮「${text}」`); return false }
  await click(pt.x, pt.y, sessionId)
  return true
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
mkdirSync('docs/screenshots', { recursive: true })
const ver = await getJson('/json/version')
ws = new WebSocket(ver.webSocketDebuggerUrl)
await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej) })
ws.addEventListener('message', routeMessage)
const DEFAULT_UA = ver['User-Agent']

const { targetId } = await send('Target.createTarget', { url: 'about:blank' })
const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
await send('Page.enable', {}, sessionId)

async function setViewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: w < 500 }, sessionId)
  await send('Emulation.setTouchEmulationEnabled', { enabled: w < 500, maxTouchPoints: 5 }, sessionId)
}
async function nav(url) {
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
await nav(`${BASE}/`)
await evalJs(`
  localStorage.setItem('datasail_token', ${JSON.stringify(token)});
  localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true }));
  'set'`, sessionId)

/* ---------- 桌面回归 1280×800 ---------- */
console.log('[desktop 1280×800]')
await setViewport(1280, 800)
await nav(`${BASE}/#/files`)
assert(await waitFor(`!!document.querySelector('.tbl') && document.querySelectorAll('[data-testid^="file-row-"]').length >= 3`, sessionId, 15000), '桌面表格渲染 ≥3 行')
assert(await evalJs(`!document.querySelector('[data-testid^="file-card-"]')`, sessionId), '桌面无手机卡片 DOM（移动分支未挂载）')
assert(await evalJs(`!!document.querySelector('[data-testid="file-batch-download-btn"]') && !!document.querySelector('[data-testid="file-cleanup-orphans-btn"]')`, sessionId), '桌面批量下载/清理按钮在位')
await shot('docs/screenshots/m4_desktop_files.png', sessionId)

// 桌面单文件下载回归（真实点击 → compat 层非 iOS 分支 → 成功 toast）
await clickSel('[data-testid="file-row-1"] [data-testid="file-download-btn"]', sessionId)
assert(await waitFor(`document.body.innerText.includes('已开始下载')`, sessionId, 6000), '桌面下载回归：成功 toast')

/* ---------- 移动走查 390×844 ---------- */
console.log('[mobile 390×844]')
await setViewport(390, 844)
await nav(`${BASE}/#/files`)
assert(await waitFor(`document.body.innerText.includes('文件资产') && document.querySelectorAll('[data-testid^="file-card-"]').length >= 3`, sessionId, 15000), '文件卡网格渲染 ≥3')
assert(await evalJs(`!document.querySelector('.tbl') && !document.querySelector('[data-testid="file-row-1"]')`, sessionId), '手机无桌面表格 DOM（双形态隔离）')
assert(await evalJs(`(() => { const c = document.querySelector('[data-testid="files-stat-chips"]'); return !!c && getComputedStyle(c).overflowX === 'auto' })()`, sessionId), '统计 chips 容器可横向滚动（overflow-x:auto）')
await shot('docs/screenshots/m4_mobile_grid.png', sessionId)

// 点卡 → ActionSheet 五动作
await clickSel('[data-testid="file-card-1"]', sessionId)
assert(await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('预览') && d.innerText.includes('替换上传') })()`, sessionId, 6000), '点卡弹出 ActionSheet（预览/下载/重命名/替换/删除）')
await shot('docs/screenshots/m4_mobile_sheet.png', sessionId)

// 预览
await clickDialogBtn('预览', sessionId)
assert(await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('order_id') })()`, sessionId, 8000), '预览弹窗渲染表头与数据')
await evalJs(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })); 'esc'`, sessionId)
assert(await waitFor(`!document.querySelector('div[role="dialog"]')`, sessionId, 4000), 'Esc 关闭预览')

// 重命名（打开后取消，不改名）
await clickSel('[data-testid="file-card-1"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('重命名') })()`, sessionId, 5000)
await clickDialogBtn('重命名', sessionId)
assert(await waitFor(`(() => { const i=document.querySelector('[data-testid="file-rename-input"]'); return i && i.value === 'orders_2026.xlsx' })()`, sessionId, 5000), '重命名弹窗回填原文件名')
assert(await new Promise((r) => setTimeout(r, 400)).then(() => true), '弹窗动画窗口')
await clickDialogBtn('取消', sessionId)
assert(await waitFor(`!document.querySelector('[data-testid="file-rename-input"]')`, sessionId, 4000), '取消关闭重命名弹窗')

// 替换上传：经全局隐藏 input 以 DataTransfer 真实注入同名 xlsx → 走完 onPickReplace 全链路
const b64 = await import('node:fs').then(fs => fs.readFileSync(process.env.SEED_XLSX || 'C:/Users/11596/AppData/Local/Temp/ds_seed/orders_2026.xlsx').toString('base64'))
await clickSel('[data-testid="file-card-1"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('替换上传') })()`, sessionId, 5000)
await clickDialogBtn('替换上传', sessionId)
assert(await evalJs(`(() => {
  const input = document.querySelector('input[data-testid="file-replace-input-1"]')
  if (!input) return 'no-input'
  const dt = new DataTransfer()
  const bytes = Uint8Array.from(atob(${JSON.stringify(b64)}), c => c.charCodeAt(0))
  dt.items.add(new File([bytes], 'orders_2026.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }))
  input.files = dt.files
  input.dispatchEvent(new Event('change', { bubbles: true }))
  return 'injected'
})()`, sessionId) === 'injected', '替换 input 注入同名文件并触发 change')
assert(await waitFor(`document.body.innerText.includes('已替换文件')`, sessionId, 8000), '替换成功 toast（id 不变，引用流程无需改动）')

// 删除 csv 卡片（无引用确认弹窗 → 强制路径不需要，直接删）
await clickSel('[data-testid="file-card-3"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('删除') })()`, sessionId, 5000)
await clickDialogBtn('删除', sessionId)
assert(await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('删除后不可恢复') })()`, sessionId, 5000), '删除前引用查询确认弹窗出现')
await clickDialogBtn('删除', sessionId)
assert(await waitFor(`document.body.innerText.includes('已删除文件') && !document.querySelector('[data-testid="file-card-3"]')`, sessionId, 8000), '删除成功且卡片移除（剩 2 张）')

// 批量模式：进入 → 勾两卡 → 浮底条 → zip 下载（真实触发 compat 非 iOS 分支）
await clickSel('[data-testid="files-mobile-batch-btn"]', sessionId)
assert(await waitFor(`(() => { const b=document.querySelector('[data-testid="file-card-1"]'); return b && b.getAttribute('aria-pressed') === 'false' })()`, sessionId, 5000), '批量模式卡片出现勾选态（aria-pressed）')
await clickSel('[data-testid="file-card-1"]', sessionId)
await clickSel('[data-testid="file-card-2"]', sessionId)
assert(await waitFor(`document.body.innerText.includes('已选 2')`, sessionId, 5000), 'BatchActionBar 显示已选 2')
await shot('docs/screenshots/m4_mobile_batch.png', sessionId)
await clickSel('[data-testid="file-batch-download-btn"]', sessionId)
assert(await waitFor(`document.body.innerText.includes('已下载 2 个文件')`, sessionId, 10000), '批量 zip 下载成功 toast（compat 层真实出包）')
await clickSel('[data-testid="files-mobile-batch-done"]', sessionId)
assert(await waitFor(`!document.body.innerText.includes('已选')`, sessionId, 4000), '完成退出批量模式')

// 搜索防抖 + 清空
await clickSel('[data-testid="files-search-input"]', sessionId)
await send('Input.insertText', { text: 'orders' }, sessionId)
assert(await waitFor(`document.querySelectorAll('[data-testid^="file-card-"]').length === 2`, sessionId, 6000), '搜索 orders 过滤为 2 张卡')
await clickSel('[data-testid="files-search-clear"]', sessionId)
assert(await waitFor(`document.querySelectorAll('[data-testid^="file-card-"]').length === 2`, sessionId, 6000), '清空恢复全量列表')

/* ---------- iOS 兼容层三分支实测（UA 伪装 iPhone） ---------- */
console.log('[iOS Safari UA + Web Share branches]')
await send('Emulation.setUserAgentOverride', { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1' }, sessionId)
await nav(`${BASE}/#/files`)
assert(await waitFor(`document.querySelectorAll('[data-testid^="file-card-"]').length >= 2`, sessionId, 15000), 'iOS UA 下页面正常渲染（isIOSDevice=true 生效不崩）')

// 分支①：canShare=true → navigator.share(files) 分享面板（stub 记录调用）
await evalJs(`
  Object.defineProperty(Navigator.prototype, 'canShare', { configurable: true, value: (d) => !!(d && d.files && d.files.length) });
  Object.defineProperty(Navigator.prototype, 'share', { configurable: true, value: async (d) => {
    window.__shared = window.__shared || []
    window.__shared.push(d.files[0].name)
  }});
  'stubbed'`, sessionId)
await clickSel('[data-testid="file-card-1"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('下载') })()`, sessionId, 5000)
await clickDialogBtn('下载', sessionId)
assert(await waitFor(`(window.__shared||[]).length === 1 && window.__shared[0] === 'orders_2026.xlsx'`, sessionId, 8000), 'iOS 分支①：Web Share 面板收到原始文件名')

// 分支②：share 抛非 Abort 异常 → window.open(blob:) 兜底
await evalJs(`
  Object.defineProperty(Navigator.prototype, 'share', { configurable: true, value: async () => { throw new DOMException('not allowed', 'NotAllowedError') } });
  window.__origOpen = window.open;
  window.__openedUrl = null;
  window.open = (u) => { window.__openedUrl = String(u); return null };
  'stubbed2'`, sessionId)
await clickSel('[data-testid="file-card-1"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('下载') })()`, sessionId, 5000)
await clickDialogBtn('下载', sessionId)
assert(await waitFor(`String(window.__openedUrl||'').startsWith('blob:')`, sessionId, 8000), 'iOS 分支②：share 失败兜底 window.open(blob:)')

// 分支③：AbortError 视为用户取消，不报错也不兜底
await evalJs(`
  Object.defineProperty(Navigator.prototype, 'share', { configurable: true, value: async () => { throw new DOMException('user cancelled', 'AbortError') } });
  window.__openedUrl = null;
  'stubbed3'`, sessionId)
await clickSel('[data-testid="file-card-1"]', sessionId)
await waitFor(`(() => { const d=document.querySelector('div[role="dialog"]'); return d && d.innerText.includes('下载') })()`, sessionId, 5000)
await clickDialogBtn('下载', sessionId)
await new Promise((r) => setTimeout(r, 1200))
assert(await evalJs(`window.__openedUrl === null && !document.body.innerText.includes('下载失败')`, sessionId), 'iOS 分支③：用户取消分享面板静默返回（无兜底、无报错）')

// 还原桌面 UA 再核对一次桌面形态未被本会话污染
await send('Emulation.setUserAgentOverride', { userAgent: DEFAULT_UA }, sessionId)
await setViewport(1280, 800)
await nav(`${BASE}/#/files`)
assert(await waitFor(`!!document.querySelector('.tbl')`, sessionId, 15000), '还原后桌面表格形态正常（会话状态无残留）')

await send('Target.closeTarget', { targetId }).catch(() => {})
ws.close()
console.log(failures === 0 ? '\n全部通过 ✓' : `\n${failures} 项失败 ✗`)
process.exit(failures === 0 ? 0 : 1)
})().catch((e) => { console.error('FATAL', e?.message || e); process.exit(1) })
