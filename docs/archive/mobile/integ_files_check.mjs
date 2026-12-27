// INTEG-M 补充探针：FilesPage 移动卡片网格在库非空时的渲染（主走查时库为空只能验空态）。
// 前置：vite @5213（main 合并树）+ backend @8000 + Edge --remote-debugging-port=9228。
import { writeFileSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5213'
const DEBUG_PORT = 9228
let msgId = 0
const pending = new Map()
let ws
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
    setTimeout(() => pending.has(id) && (pending.delete(id), rej(new Error('cdp timeout'))), 15000)
  })
}
const evalJs = async (expression, sessionId) => {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true }, sessionId)
  if (r.exceptionDetails) throw new Error('eval: ' + r.exceptionDetails.text)
  return r.result?.value
}

;(async () => {
  const { default: http } = await import('node:http')
  const login = () => new Promise((resolve, reject) => {
    const body = JSON.stringify({ username: 'admin', password: 'admin123' })
    const req = http.request({ host: '127.0.0.1', port: 8000, path: '/api/auth/login', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } }, (r2) => { let d = ''; r2.on('data', (c) => (d += c)); r2.on('end', () => resolve(JSON.parse(d).access_token)) })
    req.on('error', reject); req.end(body)
  })
  const ver = await new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port: DEBUG_PORT, path: '/json/version' }, (r2) => { let d = ''; r2.on('data', (c) => (d += c)); r2.on('end', () => resolve(JSON.parse(d))) }).on('error', reject)
  })
  ws = new WebSocket(ver.webSocketDebuggerUrl)
  await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej) })
  ws.addEventListener('message', routeMessage)

  const token = await login()
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' })
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
  await send('Page.enable', {}, sessionId)
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true }, sessionId)
  await send('Page.navigate', { url: `${BASE}/` }, sessionId)
  await new Promise((r) => setTimeout(r, 2500))
  await evalJs(`localStorage.setItem('datasail_token', ${JSON.stringify(token)}); localStorage.setItem('datasail_me', JSON.stringify({ id: 1, username: 'admin', is_admin: true })); 'ok'`, sessionId)
  await send('Page.navigate', { url: `${BASE}/#/files` }, sessionId)
  await new Promise((r) => setTimeout(r, 3500))
  const cards = await evalJs(`document.querySelectorAll('[data-testid^="file-card-"]').length`, sessionId)
  const chips = await evalJs(`document.body.innerText.match(/共\\s*\\d+/)?.[0] || ''`, sessionId)
  const hscroll = await evalJs(`document.documentElement.scrollWidth <= window.innerWidth + 1`, sessionId)
  const s = await send('Page.captureScreenshot', { format: 'png' }, sessionId)
  writeFileSync('docs/screenshots/integ_m_mobile_files_seeded.png', Buffer.from(s.data, 'base64'))
  console.log(JSON.stringify({ cards, chips, noHScroll: hscroll }))
  process.exit(0)
})().catch((e) => { console.error('FATAL', e.message); process.exit(1) })
