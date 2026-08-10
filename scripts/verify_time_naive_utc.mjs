// 验证 time.ts 核心语义：naive UTC 串在 Asia/Shanghai 下渲染为本地时间（+8h）
// 用法: TZ=Asia/Shanghai node scripts/verify_time.ts  （tsx 不可用时直接复制逻辑）
const pad2 = (n) => String(n).padStart(2, '0')

function parseServerTime(iso) {
  if (!iso) return null
  const s = /Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : iso + 'Z'
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}
function fmtTime(iso, fallback = '—') {
  const d = parseServerTime(iso)
  return d ? d.toLocaleString() : fallback
}
function fmtRelative(iso, fallback = '—') {
  const d = parseServerTime(iso)
  if (!d) return fallback
  const diff = Date.now() - d.getTime()
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
}

let failures = 0
const check = (name, actual, expect) => {
  const ok = actual === expect
  if (!ok) failures++
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got=${JSON.stringify(actual)} expect=${JSON.stringify(expect)}`)
}

// 1) 核心验收：naive UTC "04:00" → 上海本地 12:00
const d = parseServerTime('2026-08-10T04:00:00')
check('parseServerTime naive -> Date', d.toISOString(), '2026-08-10T04:00:00.000Z')
check('tz offset', new Date().getTimezoneOffset(), -480)
check('toLocaleString 12:00', d.toLocaleString('zh-CN', { hour12: false }), '2026/8/10 12:00:00')
check('fmtTime naive 含本地 12:00', /12:00/.test(fmtTime('2026-08-10T04:00:00')), true)

// 2) 带偏移串不重复补 Z
check('parseServerTime offset ok', parseServerTime('2026-08-10T04:00:00Z').toISOString(), '2026-08-10T04:00:00.000Z')
check('parseServerTime +08:00', parseServerTime('2026-08-10T12:00:00+08:00').toISOString(), '2026-08-10T04:00:00.000Z')
check('fmtTime offset', /12:00/.test(fmtTime('2026-08-10T12:00:00+08:00')), true)

// 3) 非法/空输入
check('parseServerTime null', parseServerTime(null), null)
check('parseServerTime bad', parseServerTime('not-a-date'), null)
check('fmtTime fallback', fmtTime(null, '-'), '-')

// 4) fmtRelative：naive 时刻转本地计算（取 2h2m 前，稳稳落在「2 小时前」桶内）
const past = new Date(Date.now() - 2 * 3600_000 - 120_000).toISOString().slice(0, 19) // 本地now-2h2m 的 naive 串
check('fmtRelative 2h前', fmtRelative(past), '2 小时前')

// 5) 边界：跨日（naive UTC 16:30 → 本地次日 00:30）——next_run_at 深夜触发场景
const late = parseServerTime('2026-08-10T16:30:00')
const lateLocal = `${late.getFullYear()}-${pad2(late.getMonth() + 1)}-${pad2(late.getDate())} ${pad2(late.getHours())}:${pad2(late.getMinutes())}`
check('naive 16:30 UTC -> 本地次日 00:30', lateLocal, '2026-08-11 00:30')

console.log(failures === 0 ? '\nALL PASS' : `\n${failures} FAILURES`)
process.exit(failures === 0 ? 0 : 1)
