// 清理 Edge 调试实例的多余标签页：只保留一个 about:blank。
const port = process.argv[2] || '9225'
function getJson(path) {
  return new Promise((resolve, reject) => {
    import('node:http').then(({ default: http }) => {
      const req = http.get({ host: '127.0.0.1', port, path, timeout: 4000 }, (res) => {
        let d = ''
        res.on('data', (c) => (d += c))
        res.on('end', () => { try { resolve(JSON.parse(d)) } catch (e) { reject(new Error(d.slice(0, 60))) } })
      })
      req.on('timeout', () => req.destroy(new Error('http timeout')))
      req.on('error', reject)
    })
  })
}
let keepAlive = true
for (const t of await getJson('/json/list')) {
  if (t.type !== 'page') continue
  if (t.url === 'about:blank' && keepAlive) { keepAlive = false; continue }
  await getJson(`/json/close/${t.id}`).catch(() => {})
}
const left = (await getJson('/json/list')).filter((t) => t.type === 'page')
console.log(`remaining pages: ${left.length}`, left.map((t) => t.url.slice(0, 40)))
process.exit(0)
