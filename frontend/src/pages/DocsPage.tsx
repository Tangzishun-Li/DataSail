// 内置官方文档：快速开始 / 数据源 / 节点参考 / DSL 双轨 / API 调用 / API Key / 思维链示例 / 部署与运维
// 左侧固定侧边目录（滚动高亮 + 小节缩进），窄屏降级为可折叠目录
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import GuideLink from '../components/GuideLink'

interface TocSub {
  id: string
  label: string
}
interface TocSection {
  id: string
  no: string
  title: string
  sub: string
  subs?: TocSub[]
}

const SECTIONS: TocSection[] = [
  {
    id: 'sec-quick',
    no: '01',
    title: '快速开始',
    sub: '5 分钟跑通第一个数据端口',
    subs: [
      { id: 'card-quick-flow', label: '完整链路' },
      { id: 'card-quick-modes', label: '两种编辑模式' },
    ],
  },
  {
    id: 'sec-templates',
    no: '02',
    title: '流程模板库',
    sub: '8 个场景模板 · 一键新建 · 模板资产迁移',
    subs: [
      { id: 'card-tpl-list', label: '模板一览' },
      { id: 'card-tpl-ds', label: '数据源绑定与字段匹配' },
      { id: 'card-tpl-my-export', label: '我的模板导出 / 导入' },
    ],
  },
  {
    id: 'sec-datasource',
    no: '03',
    title: '数据源',
    sub: 'MySQL / PostgreSQL / SQLite · SSL · 测试历史',
    subs: [
      { id: 'card-ds-types', label: '支持的数据库' },
      { id: 'card-ds-ssl', label: 'SSL/TLS 选项' },
      { id: 'card-ds-test-history', label: '测试历史' },
      { id: 'card-ds-readonly', label: '只读安全' },
    ],
  },
  {
    id: 'sec-nodes',
    no: '04',
    title: '节点参考',
    sub: '11 种节点 · 傻瓜式 + 专业式',
    subs: [
      { id: 'card-node-start', label: '开始' },
      { id: 'card-node-query', label: '数据查询' },
      { id: 'card-node-const', label: '常量数据' },
      { id: 'card-node-join', label: '表连接' },
      { id: 'card-node-set', label: '集合运算' },
      { id: 'card-node-transform', label: '数据转换' },
      { id: 'card-node-script', label: '脚本计算' },
      { id: 'card-node-branch', label: '条件分支' },
      { id: 'card-node-chart', label: '图表' },
      { id: 'card-node-window', label: '窗口函数' },
      { id: 'card-node-output', label: '输出' },
    ],
  },
  {
    id: 'sec-api',
    no: '05',
    title: '发布与开放 API',
    sub: '版本迭代 · curl/Python/JS 调用 · 错误码',
    subs: [
      { id: 'card-api-versions', label: '版本自然迭代' },
      { id: 'card-api-curl', label: '调用示例（curl）' },
      { id: 'card-api-openapi', label: 'OpenAPI 文档与调试台' },
      { id: 'card-api-langs', label: '调试台多语言示例' },
      { id: 'card-api-paging', label: '分页 / 流式 / CSV 导出' },
      { id: 'card-api-chart', label: '图表导出' },
      { id: 'card-api-history', label: '运行历史（监控）' },
      { id: 'card-api-errors', label: '错误码' },
    ],
  },
  {
    id: 'sec-webhook',
    no: '06',
    title: 'Webhook 触发与验签',
    sub: '无鉴权 URL · 投递签名 HMAC-SHA256',
    subs: [
      { id: 'card-webhook-trigger', label: '生成与调用' },
      { id: 'card-webhook-signature', label: '投递签名（HMAC-SHA256）' },
      { id: 'card-webhook-verify', label: '消费方验签示例' },
    ],
  },
  {
    id: 'sec-apikey',
    no: '07',
    title: 'API Key',
    sub: '作用域 · 过期 · 限流',
    subs: [{ id: 'card-key-isolation', label: '与登录态完全隔离' }],
  },
  {
    id: 'sec-benchmark',
    no: '08',
    title: '思维链基准',
    sub: '18 节点电商经营分析',
    subs: [
      { id: 'bench-map', label: '思维导图' },
      { id: 'card-bench-steps', label: '用平台搭建该思维链' },
    ],
  },
  {
    id: 'sec-interact',
    no: '09',
    title: '编辑体验',
    sub: '功能区 · 撤销重做 · 手势 · 字段字典 · 冻结首列',
    subs: [
      { id: 'card-ix-ribbon', label: '功能区' },
      { id: 'card-ix-undo', label: '撤销 / 重做' },
      { id: 'card-ix-gesture', label: '画布手势' },
      { id: 'card-ix-dict', label: '字段字典' },
      { id: 'card-ix-notes', label: '备注与多行文本' },
      { id: 'card-ix-freeze', label: '结果表首列冻结' },
    ],
  },
  {
    id: 'sec-share',
    no: '10',
    title: '导入导出与分享',
    sub: '跨环境迁移 · 二维码 · 移动端 · 只读链接',
    subs: [
      { id: 'card-share-export', label: '导出 / 导入' },
      { id: 'card-share-qr', label: '分享二维码' },
      { id: 'card-share-mobile', label: '分享页移动端' },
      { id: 'card-share-link', label: '只读分享链接' },
      { id: 'card-share-testcases', label: '测试用例集导出 / 导入' },
    ],
  },
  {
    id: 'sec-account',
    no: '11',
    title: '账号与安全',
    sub: '强制 2FA · 恢复码 · 管理员重置 · 批量建号',
    subs: [
      { id: 'card-acct-force2fa', label: '强制 2FA 策略' },
      { id: 'card-acct-recovery', label: '2FA 恢复码' },
      { id: 'card-acct-admin-reset', label: '管理员清 2FA' },
      { id: 'card-acct-batch-import', label: '用户批量导入' },
    ],
  },
  {
    id: 'sec-schedule',
    no: '12',
    title: '调度与日历',
    sub: '跳过下一次运行 · 月历视图',
    subs: [
      { id: 'card-sched-skip', label: '跳过下一次运行' },
      { id: 'card-sched-calendar', label: '调度日历视图' },
    ],
  },
  {
    id: 'sec-notify',
    no: '13',
    title: '通知中心',
    sub: '声音提示 · 类型开关 · 发送测试通知',
    subs: [
      { id: 'card-notify-sound', label: '声音与类型开关' },
      { id: 'card-notify-test', label: '发送测试通知' },
    ],
  },
  {
    id: 'sec-flowmgmt',
    no: '14',
    title: '流程管理与统计',
    sub: '运行统计 · 标签治理',
    subs: [
      { id: 'card-flow-stats', label: '流程运行统计' },
      { id: 'card-flow-tags', label: '流程标签管理' },
    ],
  },
  {
    id: 'sec-faq',
    no: '15',
    title: '常见问题',
    sub: '布局 / 保存 / 管理',
    subs: [
      { id: 'card-faq-layout', label: '节点位置乱/重叠' },
      { id: 'card-faq-save', label: '没保存就离开' },
      { id: 'card-faq-manage', label: '流程很多怎么管理' },
    ],
  },
  {
    id: 'sec-deploy',
    no: '16',
    title: '部署与运维',
    sub: 'Docker 部署 · 环境变量 · 备份 · 日志 · 自动更新',
    subs: [
      { id: 'card-deploy-quickstart', label: '快速部署' },
      { id: 'card-deploy-config', label: '关键环境变量' },
      { id: 'card-deploy-backup', label: '备份 / 恢复' },
      { id: 'card-deploy-ops', label: '运维基本盘' },
      { id: 'card-deploy-update', label: '桌面端自动更新' },
    ],
  },
  {
    id: 'sec-collect',
    no: '17',
    title: '表单收集',
    sub: '创建→分享→收集→分析全闭环 · 18种字段类型 · 企业集成 · AI能力',
    subs: [
      { id: 'collect-quick', label: '快速上手' },
      { id: 'collect-fields', label: '字段与校验' },
      { id: 'collect-share', label: '分享与收集' },
      { id: 'collect-enterprise', label: '企业集成' },
      { id: 'collect-ai', label: 'AI 能力' },
      { id: 'collect-templates', label: '模板与市场' },
      { id: 'collect-trash', label: '回收站与数据管理' },
      { id: 'collect-api', label: 'API 速查表' },
      { id: 'collect-faq', label: 'FAQ' },
    ],
  },
]

/* 展平锚点：小节 → 归属章节（滚动高亮用） */
const ANCHOR_SECTION: Record<string, string> = {}
for (const s of SECTIONS) {
  ANCHOR_SECTION[s.id] = s.id
  for (const sub of s.subs ?? []) ANCHOR_SECTION[sub.id] = s.id
}

/* ================= 全文搜索（Run19-A） ================= */

/* 命中高亮 / 未命中置灰 / 首个命中闪烁的样式类（字面量写在此处以供 Tailwind 扫描生成） */
const SEARCH_HIT_CLS = ['ring-1', 'ring-[var(--accent)]/40']
const SEARCH_DIM_CLS = ['opacity-35']
const SEARCH_FLASH_CLS = ['animate-pulse', 'ring-2', 'ring-[var(--accent)]/70']

/* 中英别名：用户可能用英文关键词搜中文功能（如 cron → 定时任务） */
const SEARCH_ALIASES: Record<string, string[]> = {
  cron: ['定时任务', '定时'],
  export: ['导出'],
  import: ['导入'],
}

interface SearchHits {
  ids: string[] // 按文档顺序排列的命中元素 id
  sections: Set<string> // 有命中的章节
  total: number
}

const EMPTY_HITS: SearchHits = { ids: [], sections: new Set(), total: 0 }

const reducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

/* ================= 基础排版件 ================= */

function SectionHeading({ id, no, title }: { id: string; no: string; title: string }) {
  return (
    <h2 id={id} data-sec={id} data-title={title} className="mb-3 mt-10 flex scroll-mt-28 items-baseline gap-2.5 border-b border-[var(--border-soft)] pb-2">
      <span className="font-mono text-[11px] font-semibold tracking-[0.16em] text-[var(--accent)]">{no}</span>
      <span className="text-[17px] font-bold tracking-tight text-[var(--text)]">{title}</span>
    </h2>
  )
}

function Card({ id, title, children }: { id?: string; title: string; children: ReactNode }) {
  const sec = id ? ANCHOR_SECTION[id] : undefined
  return (
    <section id={id} data-title={title} data-sec={sec} className={`card mb-3 rounded-xl p-4 transition-opacity duration-200 ${id ? 'scroll-mt-24' : ''}`}>
      <h3 className="mb-2 flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text)]">
        <span className="h-3.5 w-1 shrink-0 rounded-full bg-gradient-to-b from-[var(--accent)] to-[var(--accent-dim)]" />
        {title}
      </h3>
      <div className="text-[13px] leading-relaxed text-[var(--text-2)]">{children}</div>
    </section>
  )
}

function CalloutIcon({ kind }: { kind: 'info' | 'warn' }) {
  if (kind === 'warn') {
    return (
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden className="mt-0.5 shrink-0">
        <path
          d="M8 1.5 15 13.5H1L8 1.5Z"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinejoin="round"
        />
        <path d="M8 6.2v3.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        <circle cx="8" cy="11.4" r="0.9" fill="currentColor" />
      </svg>
    )
  }
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden className="mt-0.5 shrink-0">
      <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.4" />
      <path d="M8 7.2v3.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      <circle cx="8" cy="5" r="0.9" fill="currentColor" />
    </svg>
  )
}

/* 提示块（info / warn）：彩色左边条 + 图标 */
function Callout({ kind, title, id, sec, children }: { kind: 'info' | 'warn'; title?: string; id?: string; sec?: string; children: ReactNode }) {
  const isWarn = kind === 'warn'
  const palette = isWarn
    ? { box: 'border-[var(--warn)]/25 bg-[var(--warn)]/[0.06]', bar: 'bg-[var(--warn)]', head: 'text-[var(--text-warn)]' }
    : { box: 'border-[var(--accent)]/25 bg-[var(--accent)]/[0.06]', bar: 'bg-[var(--accent)]', head: 'text-[var(--text-info)]' }
  return (
    <div id={id} data-title={title} data-sec={sec} className={`my-3 flex gap-3 overflow-hidden rounded-lg border px-4 py-3 ${palette.box}`}>
      <span className={`w-1 shrink-0 self-stretch rounded-full ${palette.bar}`} />
      <CalloutIcon kind={kind} />
      <div className="min-w-0 text-[12.5px] leading-relaxed text-[var(--text)]">
        {title && <div className={`mb-0.5 font-semibold ${palette.head}`}>{title}</div>}
        <div>{children}</div>
      </div>
    </div>
  )
}

/* 代码块：窗口点 + 可选标签 + hover 淡入复制按钮 */
function CodeBlock({ code, label }: { code: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(code)
    } catch {
      try {
        const ta = document.createElement('textarea')
        ta.value = code
        ta.style.position = 'fixed'
        ta.style.opacity = '0'
        document.body.appendChild(ta)
        ta.select()
        document.execCommand('copy')
        ta.remove()
      } catch {
        return
      }
    }
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1600)
  }
  return (
    <div className="group relative mb-3 overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]">
      <div className="flex items-center gap-1.5 border-b border-[var(--border)] bg-[var(--bg1)] px-3 py-1.5">
        <span className="h-2 w-2 rounded-full bg-[var(--danger)]/70" />
        <span className="h-2 w-2 rounded-full bg-[var(--warn)]/70" />
        <span className="h-2 w-2 rounded-full bg-[var(--ok)]/70" />
        {label && <span className="ml-2 font-mono text-[10px] text-[var(--text-3)]">{label}</span>}
        <button
          type="button"
          onClick={copyCode}
          aria-label="复制代码"
          className={`ml-auto flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] transition-all duration-200 ${
            copied
              ? 'border-[var(--ok)]/40 bg-[var(--ok)]/10 text-[var(--text-ok)]'
              : 'border-transparent text-[var(--text-3)] opacity-0 hover:text-[var(--text)] focus-visible:opacity-100 group-hover:opacity-100'
          }`}
        >
          {copied ? (
            <>
              <svg width="10" height="10" viewBox="0 0 12 12" fill="none" aria-hidden>
                <path d="M2 6.5 4.8 9 10 3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              已复制
            </>
          ) : (
            <>
              <svg width="10" height="10" viewBox="0 0 12 12" fill="none" aria-hidden>
                <rect x="3.5" y="3.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.2" />
                <path d="M8.5 3.5V2.8A1.3 1.3 0 0 0 7.2 1.5H2.8A1.3 1.3 0 0 0 1.5 2.8v4.4a1.3 1.3 0 0 0 1.3 1.3h.7" stroke="currentColor" strokeWidth="1.2" />
              </svg>
              复制
            </>
          )}
        </button>
      </div>
      <pre className="m-0 overflow-x-auto p-3.5 font-mono text-[11px] leading-relaxed text-[var(--text-2)]">{code}</pre>
    </div>
  )
}

/* ================= 思维导图 ================= */

function MindNode({ label, sub, color = '#3b82f6' }: { label: string; sub?: string; color?: string }) {
  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 shadow-[var(--shadow-low)] transition-colors duration-150 hover:border-[var(--border-strong)]">
      <div className="flex items-center gap-1.5 whitespace-nowrap text-[12px] font-medium text-[var(--text)]">
        <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: color, boxShadow: `0 0 6px ${color}88` }} />
        {label}
      </div>
      {sub && <div className="mt-0.5 whitespace-nowrap text-[10px] text-[var(--text-3)]">{sub}</div>}
    </div>
  )
}

/* 思维链思维导图：CSS 树（每层缩进 + 连接线），横排展开 */
function MindMap({ root, children }: { root: ReactNode; children: ReactNode[] }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--bg-inset)] p-5">
      <div className="flex w-max items-start">
        <div className="flex flex-col items-center justify-center pr-4">{root}</div>
        <div className="space-y-3 border-l-2 border-[var(--border-strong)] pl-4">
          {children.map((c, i) => (
            <div key={i} className="flex items-start gap-3">
              <div className="mt-3 h-px w-3 bg-[var(--border-strong)]" />
              <div className="space-y-1.5">{c}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

/* ================= 侧边目录 ================= */

function TocSidebar({ active, anchor, onJump }: { active: string; anchor: string; onJump: (id: string) => void }) {
  return (
    <aside className="sticky top-6 hidden w-60 shrink-0 lg:block">
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg1)]/95 p-3 shadow-[var(--shadow-low)] backdrop-blur">
        <div className="mb-2 flex items-center justify-between px-1">
          <span className="text-[11px] font-semibold tracking-[0.12em] text-[var(--text-3)]">本页目录</span>
          <span className="rounded-full border border-[var(--border)] bg-[var(--bg2)] px-1.5 py-px font-mono text-[9px] text-[var(--text-3)]">
            {SECTIONS.length} 节
          </span>
        </div>
        <nav className="max-h-[calc(100vh-11rem)] space-y-0.5 overflow-y-auto pr-1">
          {SECTIONS.map((s) => {
            const isActive = active === s.id
            return (
              <div key={s.id}>
                <button
                  type="button"
                  onClick={() => onJump(s.id)}
                  aria-current={isActive ? 'true' : undefined}
                  className={`relative flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-all duration-150 ${
                    isActive
                      ? 'bg-[var(--accent-soft)] text-[var(--text)] shadow-[inset_0_0_0_1px_rgba(59,130,246,0.4)]'
                      : 'text-[var(--text-2)] hover:bg-white/[0.05] hover:text-[var(--text)]'
                  }`}
                >
                  {isActive && <span className="absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-[var(--accent)]" />}
                  <span className={`font-mono text-[10px] ${isActive ? 'text-[var(--accent-hover)]' : 'text-[var(--text-3)]'}`}>{s.no}</span>
                  <span className="min-w-0">
                    <span className="block truncate text-[12px] font-medium">{s.title}</span>
                    <span className={`block truncate text-[10px] ${isActive ? 'text-[var(--text-3)]' : 'text-[var(--text-3)]/80'}`}>{s.sub}</span>
                  </span>
                </button>
                {s.subs && (
                  <div className="mb-1 mt-0.5 ml-3.5 space-y-0.5 border-l border-[var(--border)] pl-2.5">
                    {s.subs.map((sub) => {
                      const isSubActive = anchor === sub.id
                      return (
                        <button
                          key={sub.id}
                          type="button"
                          onClick={() => onJump(sub.id)}
                          aria-current={isSubActive ? 'true' : undefined}
                          className={`flex w-full items-center gap-1.5 rounded-md py-1 pl-1.5 pr-2 text-left text-[11px] transition-colors duration-150 ${
                            isSubActive ? 'bg-white/[0.06] font-medium text-[var(--accent-hover)]' : 'text-[var(--text-3)] hover:text-[var(--text-2)]'
                          }`}
                        >
                          <span className={`h-1 w-1 shrink-0 rounded-full ${isSubActive ? 'bg-[var(--accent)]' : 'bg-[var(--border-strong)]'}`} />
                          <span className="truncate">{sub.label}</span>
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}

/* 移动端目录：折叠面板 */
function TocMobile({ active, onJump }: { active: string; onJump: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-3 lg:hidden">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg1)] px-3 py-2 text-[12px] font-medium text-[var(--text)] transition-colors hover:border-[var(--border-strong)]"
      >
        <span className="flex items-center gap-2">
          <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className="text-[var(--accent)]">
            <path d="M2 4.5h12M2 8h8M2 11.5h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          本页目录
          <span className="text-[var(--text-3)]">· {SECTIONS.length} 节</span>
        </span>
        <svg
          width="12"
          height="12"
          viewBox="0 0 16 16"
          fill="none"
          aria-hidden
          className={`transition-transform duration-200 ${open ? 'rotate-180' : ''}`}
        >
          <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div className="ds-slide-down mt-1.5 flex flex-wrap gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-2">
          {SECTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => {
                onJump(s.id)
                setOpen(false)
              }}
              className={`shrink-0 rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                active === s.id
                  ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--text-info)]'
                  : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)] hover:text-[var(--text)]'
              }`}
            >
              {s.no} {s.title}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/* ================= 页面 ================= */

export default function DocsPage() {
  const [active, setActive] = useState(SECTIONS[0].id)
  const [anchor, setAnchor] = useState(SECTIONS[0].id)
  const location = useLocation()

  // M7：深链直达——从空画布「查看示例」等入口带 #sec-xxx 进入时，滚动到对应小节
  useEffect(() => {
    const id = location.hash.replace(/^#/, '')
    if (!id) return
    const t = window.setTimeout(() => {
      document.getElementById(id)?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' })
    }, 80)
    return () => window.clearTimeout(t)
  }, [location.hash])

  // 滚动监听：当前视口内的章节 / 小节高亮（目录激活项跟随）
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            const sec = ANCHOR_SECTION[e.target.id]
            if (sec) {
              setActive(sec)
              setAnchor(e.target.id)
            }
            break
          }
        }
      },
      { rootMargin: '-15% 0px -65% 0px' },
    )
    const ids = new Set<string>()
    for (const s of SECTIONS) {
      ids.add(s.id)
      for (const sub of s.subs ?? []) ids.add(sub.id)
    }
    for (const id of ids) {
      const el = document.getElementById(id)
      if (el) observer.observe(el)
    }
    return () => observer.disconnect()
  }, [])

  const jump = (id: string) =>
    document.getElementById(id)?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' })

  /* ================= Run19-A 全文搜索 ================= */
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<SearchHits>(EMPTY_HITS)
  const contentRef = useRef<HTMLDivElement | null>(null)
  const flashElRef = useRef<HTMLElement | null>(null)
  const flashTimerRef = useRef<number | undefined>(undefined)
  const searching = query.trim().length >= 2

  // 搜索过滤：≥2 字符 → 命中高亮 / 未命中章节隐藏、章节内未命中项置灰 / 首个命中滚动定位+闪烁；<2 字符 → 恢复全文
  useEffect(() => {
    const q = query.trim().toLowerCase()
    const root = contentRef.current
    window.clearTimeout(flashTimerRef.current)
    if (flashElRef.current) {
      flashElRef.current.classList.remove('ds-search-flash', ...SEARCH_FLASH_CLS)
      flashElRef.current = null
    }
    if (q.length < 2) {
      root?.querySelectorAll<HTMLElement>('[data-sec]').forEach((el) => el.classList.remove('hidden'))
      root?.querySelectorAll<HTMLElement>('[data-title]').forEach((el) => {
        el.classList.remove('ds-search-hit', ...SEARCH_HIT_CLS, 'ds-search-dim', ...SEARCH_DIM_CLS)
      })
      setHits(EMPTY_HITS)
      return
    }
    const terms = [q, ...(SEARCH_ALIASES[q] ?? [])]
    const includes = (text: string) => terms.some((t) => text.toLowerCase().includes(t))

    // 章节自身标签（标题 + 副标题 + 小节名）命中
    const secHit = new Set<string>()
    for (const s of SECTIONS) {
      const labelText = [s.title, s.sub, ...(s.subs ?? []).map((x) => x.label)].join(' ')
      if (includes(labelText)) secHit.add(s.id)
    }

    // 卡片 / 小节 / 提示块：标题 + 正文全文命中（含别名展开，如 cron → 定时任务）
    const hitIds: string[] = []
    const hitSet = new Set<string>()
    const items = root?.querySelectorAll<HTMLElement>('[data-title]') ?? []
    items.forEach((el) => {
      const id = el.id
      const sec = el.dataset.sec
      if (includes(`${el.dataset.title ?? ''} ${el.textContent ?? ''}`)) {
        if (id) {
          hitIds.push(id)
          hitSet.add(id)
        }
        if (sec) secHit.add(sec)
        else {
          // 嵌套元素（如卡片内的提示块）：把归属卡片的章节也算命中
          const hostSec = el.closest<HTMLElement>('[data-sec]')?.dataset.sec
          if (hostSec) secHit.add(hostSec)
        }
      }
    })

    // 未命中章节整体隐藏
    root?.querySelectorAll<HTMLElement>('[data-sec]').forEach((el) => {
      const sec = el.dataset.sec
      el.classList.toggle('hidden', !!sec && !secHit.has(sec))
    })
    // 命中项高亮；章节内未命中项置灰（章节标题本身不置灰）
    items.forEach((el) => {
      const isHit = hitSet.has(el.id)
      const sec = el.dataset.sec
      const isHeading = el.id !== '' && el.id === sec
      el.classList.toggle('ds-search-hit', isHit)
      if (isHit) el.classList.add(...SEARCH_HIT_CLS)
      else el.classList.remove(...SEARCH_HIT_CLS)
      const dim = !!sec && secHit.has(sec) && !isHit && !isHeading
      el.classList.toggle('ds-search-dim', dim)
      if (dim) el.classList.add(...SEARCH_DIM_CLS)
      else el.classList.remove(...SEARCH_DIM_CLS)
    })

    // 首个命中滚动定位 + 闪烁高亮（1.5s 后消退）
    const firstId = hitIds[0]
    if (firstId) {
      const target = document.getElementById(firstId)
      target?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' })
      if (target) {
        target.classList.add('ds-search-flash', ...SEARCH_FLASH_CLS)
        flashElRef.current = target
        flashTimerRef.current = window.setTimeout(() => {
          target.classList.remove('ds-search-flash', ...SEARCH_FLASH_CLS)
          flashElRef.current = null
        }, 1500)
      }
    }
    setHits({ ids: hitIds, sections: secHit, total: hitIds.length })
  }, [query])

  // 卸载时清理闪烁定时器
  useEffect(() => () => window.clearTimeout(flashTimerRef.current), [])

  return (
    <div className="mx-auto flex max-w-6xl items-start gap-8 px-6 py-6">
      <TocSidebar active={active} anchor={anchor} onJump={jump} />
      <div ref={contentRef} className="min-w-0 max-w-4xl flex-1">
        {/* 页头 */}
        <div className="border-b border-[var(--border-soft)] pb-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">技术参考</h1>
            <GuideLink className="btn">图文指南 ↗</GuideLink>
          </div>

          {/* Run19-A 全文搜索：≥2 字符过滤，Esc/✕ 清空恢复 */}
          <div className="relative mt-3">
            <svg
              width="14"
              height="14"
              viewBox="0 0 16 16"
              fill="none"
              aria-hidden
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
            >
              <circle cx="7" cy="7" r="4.75" stroke="currentColor" strokeWidth="1.4" />
              <path d="M10.8 10.8 14 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            </svg>
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== 'Escape') return
                setQuery('')
                e.currentTarget.blur()
              }}
              aria-label="搜索文档"
              placeholder="搜索文档：webhook 签名 / cron / 导出…"
              className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg-inset)] py-2 pl-9 pr-8 text-[13px] text-[var(--text)] shadow-[var(--shadow-low)] outline-none transition-colors placeholder:text-[var(--text-3)] focus:border-[var(--accent)]/50 focus:bg-[var(--bg1)]"
            />
            {query !== '' && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="清空搜索"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1 text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
              >
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden>
                  <path d="M2 2l8 8M10 2l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
          <p className="mt-1.5 text-[11px] text-[var(--text-3)]">输入 ≥2 字符开始过滤；Esc 或 ✕ 清空恢复全文</p>
          {searching && hits.total > 0 && (
            <div role="status" className="mt-2 text-[11px] text-[var(--text-3)]">
              共 {hits.total} 处命中 · 命中高亮，未命中已隐藏/置灰
            </div>
          )}
          {searching && hits.total === 0 && (
            <div
              role="status"
              className="mt-2 rounded-lg border border-[var(--warn)]/25 bg-[var(--warn)]/[0.06] px-3 py-2 text-[12px] text-[var(--text-2)]"
            >
              未找到与「{query.trim()}」相关的文档内容，试试 webhook / cron / 导出…
            </div>
          )}
        </div>

        <TocMobile active={active} onJump={jump} />

        {/* 快速开始 */}
        <SectionHeading id="sec-quick" no="01" title="快速开始（5 分钟跑通第一个数据端口）" />
        <Card id="card-quick-flow" title="完整链路">
          <ol className="list-decimal space-y-1 pl-4">
            <li>「数据源」页新增连接（MySQL / PostgreSQL / SQLite），点「测试连接」确认可用。</li>
            <li>「流程」页新建流程，从左侧节点库拖入节点：<code>数据查询</code>（写 SQL）→ <code>数据转换</code>（过滤/聚合）→ <code>输出</code>。</li>
            <li>工具栏点「试运行」查看每个节点的中间输出（debug run）。</li>
            <li>点「发布」生成版本号（v1），并在「API Key」页创建 Key。</li>
            <li>调用开放端口：<code>POST /api/open/&#123;flow_id&#125;/v1</code>，请求头带 Key，请求体即流程参数。</li>
          </ol>
        </Card>
        <Card id="card-quick-modes" title="编辑两种模式（傻瓜式 + 专业式）">
          编辑器右上角可切换 <b className="text-[var(--text-info)]">可视化 / JSON</b>：
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>可视化</b>：拖节点、连线、属性面板填表单——低代码配置。</li>
            <li><b>JSON</b>：直接编辑 DSL（nodes + edges），可粘贴、批量改、版本化复用；「应用」后自动整理布局。</li>
          </ul>
        </Card>
        <Callout kind="info" title="DSL 双轨同源" id="callout-dsl-sync" sec="sec-quick">
          两种模式保存的是同一份 DSL，后端保存/执行时做同一套校验，都能跑通。
        </Callout>

        {/* 流程模板库 */}
        <SectionHeading id="sec-templates" no="02" title="流程模板库（场景一键新建）" />
        <Card id="card-tpl-list" title="内置 8 个场景模板 + 2 个上手模板">
          <p className="mb-2">
            空画布不知从哪下手？「流程」页右上角点 <b className="text-[var(--text-info)]">从模板新建</b>，或在空画布中央点
            <b className="text-[var(--text-info)]"> 从场景模板新建</b>，按分类挑选完整流程（含开始参数、SQL 骨架、输出字段与字段字典）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-[13px] leading-relaxed text-[var(--text)]">
            <li><b className="text-[var(--text)]">销售分析</b>：销售日报（按日汇总）/ 销售汇总（按月+分页）/ 商品 TopN / 订单毛利（成本×数量→毛利率）</li>
            <li><b className="text-[var(--text)]">库存管理</b>：库存查询（按分类过滤）/ 库存预警（阈值条件分支双路合并）</li>
            <li><b className="text-[var(--text)]">用户分析</b>：用户留存（两月对比 → 留存/新客/未活跃分层）</li>
            <li><b className="text-[var(--text)]">对账稽核</b>：数据对账（入库/出库数量金额核对，标记账面异常）</li>
            <li><b className="text-[var(--text)]">快速上手</b>：通用查询骨架 / 常量数据演示（无需数据源即可试跑）</li>
          </ul>
        </Card>
        <Card id="card-tpl-ds" title="数据源绑定与字段匹配">
          <p className="mb-2">
            场景模板的 SQL 节点使用占位数据源，创建时需下拉选择一个数据源（自动替换所有 SQL 节点的
            <code>datasource_id</code>）；还没有数据源时弹窗会给出明确提示并可先跳过、创建后手动配置。
          </p>
          <p>
            模板卡片标注了依赖表（如 <code>orders、products</code>）。若你的库表名/字段与模板不同，
            创建后直接在 SQL 节点中修改即可；每个模板自带字段字典（字段名 → 中文名/业务说明），试运行结果表头与属性面板都会显示。
          </p>
        </Card>
        <Card id="card-tpl-my-export" title="我的模板导出 / 导入（资产备份与迁移）">
          <p className="mb-2">
            「从模板新建」里的<b className="text-[var(--text)]">我的模板</b>保存在当前浏览器
            （localStorage）中——换浏览器、换电脑或想分享给同事时，模板选择弹窗底部提供
            <b className="text-[var(--text)]">导出模板</b>（下载 <code>datasail_templates_&#123;时间戳&#125;.json</code>）
            与<b className="text-[var(--text)]">导入模板</b>（选择 JSON 文件）两个入口：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>导出文件为 <code>schema_version: 1</code> 包裹结构；导入兼容「包裹结构」与「裸数组」两种形态，逐条校验。</li>
            <li>导入的同名模板<b className="text-[var(--text)]">并存不覆盖</b>（重新分配 key），上限 20 个，超出部分跳过并给出原因。</li>
            <li>导入后立即刷新列表；解析失败会明确提示错误，不会影响已有模板。</li>
          </ul>
        </Card>

        {/* 数据源 */}
        <SectionHeading id="sec-datasource" no="03" title="数据源" />
        <Card id="card-ds-types" title="支持的数据库">
          <p className="mb-2">MySQL、PostgreSQL、SQLite。连接密码用 Fernet 加密落库，列表页永不回显。</p>
          <p>
            SQLite 场景（快速体验）：填写 <code>options.path</code>（容器内路径，如 <code>/data/app.db</code>）；
            Docker 部署时挂载卷即可。演示数据可用 <code>examples/inventory/seed.py</code> 生成。
          </p>
        </Card>
        <Callout kind="warn" title="只读安全" id="callout-readonly" sec="sec-datasource">
          所有 SQL 节点强制只读：保存与执行时解析 SQL，拦截 DDL/DML（INSERT/UPDATE/DELETE/DROP/ALTER 等），
          参数一律用 <code>&#123;&#123;参数名&#125;&#125;</code> 绑定占位符（防注入），参数值来自请求体或「开始」节点。
        </Callout>

        <Card id="card-ds-ssl" title="SSL/TLS 选项（企业库强制加密）">
          <p className="mb-2">
            企业内网库（MySQL / PostgreSQL / SQL Server）普遍强制 TLS。新建/编辑数据源的高级区提供
            <b className="text-[var(--text)]">SSL 模式</b>下拉（不加密 <code>none</code> /
            必须加密 <code>require</code> / 校验 CA <code>verify-ca</code>，缺省 <code>none</code> 与旧版行为完全一致），
            选「校验 CA」时出现<b className="text-[var(--text)]">CA 证书路径</b>输入框：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>MySQL</b>：<code>require</code> = 加密但不校验证书；<code>verify-ca</code> = 校验证书链但<b>不校验主机名</b>（适配自签 CA 与连接地址不一致的场景）。</li>
            <li><b>PostgreSQL</b>：<code>require</code> → <code>sslmode=require</code>；<code>verify-ca</code> → <code>sslmode=verify-ca</code> + <code>sslrootcert</code>。</li>
            <li><b>SQL Server</b>：<code>require</code> → <code>encrypt=yes</code>（走系统 CA 存储，无自定义 CA 参数）；SQLite 忽略该选项。</li>
          </ul>
          <Callout kind="warn" title="CA 路径是服务端路径" id="callout-ssl-ca">
            <code>verify-ca</code> 的证书路径必须是<b>后端容器/服务可读的路径</b>（Docker 部署需挂载证书文件，见
            <code>docs/build-docker.md</code>），不是浏览器本地路径；表单填写时会校验「校验 CA 必须携带非空 CA 路径」，空值直接拒绝保存。
          </Callout>
        </Card>
        <Card id="card-ds-test-history" title="测试历史（最近 N 次可追溯）">
          <p>
            每次点「测试连接」——无论成功还是失败——都会记录一条历史（时间 / 成败 / 错误摘要，失败明细截断 500 字并记录来源 IP）。
            数据源列表行内点击<b className="text-[var(--text)]">历史图标</b>即可查看最近 20 次测试，
            排查「上次测试什么时候、报什么错」不再靠记忆；历史随数据源删除自动清理。
          </p>
        </Card>

        {/* 节点参考 */}
        <SectionHeading id="sec-nodes" no="04" title="节点参考（11 种）" />
        <div className="grid gap-3 sm:grid-cols-2">
          <Card id="card-node-start" title="开始">
            声明请求参数（名称/类型/必填/默认值/说明）。试运行与开放 API 的表单都由它自动生成；
            参数可直接被 SQL 模板与表达式引用。
          </Card>
          <Card id="card-node-query" title="数据查询">
            SQL 只读查询，<code>&#123;&#123;name&#125;&#125;</code> 绑定参数（防注入），
            可配置参数映射 <code>{"{ \"status\": \"input.status\" }"}</code>。
            <br />
            <span className="text-[var(--text-2)]">表结构辅助：选中数据源后自动加载「表结构」树（表 → 字段/类型/主键/行数），
            点击字段插入光标处，点 <code>SELECT</code> 一键生成 <code>SELECT * FROM 表</code> 模板；
            点 <code>INSERT</code> 一键生成回写模板 <code>INSERT INTO 表 (列…) VALUES (&#123;&#123;p1&#125;&#125;, …)</code>
            （勾选「排除主键」跳过主键/自增列）；
            点 <code>UPDATE</code> 一键生成 <code>UPDATE 表 SET 列 = &#123;&#123;p1&#125;&#125;, … WHERE 主键 = &#123;&#123;pkey&#125;&#125;</code>
            （无主键的表只出 SET 骨架并提示手动补 WHERE）。<br />
            <b className="text-[var(--text-warn)]">注意：SQL 节点为只读查询（sqlguard 拦截 INSERT/UPDATE 等写语句，保存/试运行均会报 422）</b>——
            INSERT/UPDATE 模板生成的是可编辑文本，把参数换成实际值后，请在目标库客户端
            （Navicat / DBeaver / sqlite3 等）中执行完成回写。</span>
          </Card>
          <Card id="card-node-const" title="常量数据">
            手工录入一组数据（字段 + 行），常用于字典表、阈值档位、固定配置，可被连接/集合节点引用。
          </Card>
          <Card id="card-node-join" title="表连接">
            按 key 合并两个上游输出：内连接 / 左连接；右侧字段可加前缀，重名字段自动加 r_。
          </Card>
          <Card id="card-node-set" title="集合运算">
            多路输入合并：并集 union（不去重）/ 交集 intersect / 差集 except（以第一路输入为准）。
          </Card>
          <Card id="card-node-transform" title="数据转换">
            七种操作：过滤 / 字段映射 / 聚合 / 去重 / 字段计算 / 排序 / 分页。
          </Card>
          <Card id="card-node-script" title="脚本计算">
            专业模式：逐条表达式顺序求值，后一条可用前一条的结果（如先算 gross 再算 tax）。
            表达式走 AST 白名单沙箱，禁属性访问与方法调用，与 filter/compute 同一安全模型。
          </Card>
          <Card id="card-node-branch" title="条件分支">
            if/else 路由：连两条出边并在连线属性中分别设「是」「否」。
          </Card>
          <Card id="card-node-chart" title="图表">
            数据处理完直接在画布里出图（对标 DataEase/Tableau 的「数据即视图」）：
            配置图表类型（柱状/折线/饼图）、X 轴分组字段、数值系列（可多系列）与聚合方式
            （求和/平均/计数/最小/最大）。聚合发生在引擎侧（纯数据计算，无 UI 依赖），
            试运行后图表节点卡片下方与结果面板直接渲染图表；发布后开放端口
            <code>?format=chart</code> 返回同样的图表配置 JSON，前端可复用渲染。
          </Card>
          <Card id="card-node-window" title="窗口函数">
            over() 分区排序：row_number 编号 / rank、dense_rank 排名（并列跳号或不跳号）/
            lag、lead 取前后行（环比）。分区内排序后计算，输出保持原行序并追加一列，
            可配合「数据转换 · 分页」做分组 TopN。
          </Card>
          <Card id="card-node-output" title="输出">
            最终 JSON 响应：字段裁剪与重命名（空数组 = 全部字段）。
          </Card>
        </div>

        {/* 发布与 API */}
        <SectionHeading id="sec-api" no="05" title="发布与开放 API" />
        <Card id="card-api-versions" title="版本自然迭代">
          <p>
            每次点「发布」自动迭代版本号：v1 → v2 → v3…，旧版本 URL 永久可用，互不影响（版本隔离）。
            流程卡片与编辑器顶部的绿色徽标显示当前最新版本。
          </p>
        </Card>
        <Card id="card-api-curl" title="调用示例（curl）">
          <CodeBlock
            label="curl · bash"
            code={`# 1) 创建 Key 后得到：ds_live_xxxxxxxxxx
# 2) POST 调用（请求体 = 流程参数）：
curl -X POST http://127.0.0.1:8000/api/open/1/v1 \\
  -H "Authorization: Bearer ***" \\
  -H "Content-Type: application/json" \\
  -d '{"status": "PAID", "min_amount": 100}'

# 3) GET 调用（query string = 流程参数，JSON 可解析的自动转类型）：
curl "http://127.0.0.1:8000/api/open/1/v1?status=PAID&min_amount=100"
# 数组/数字/布尔：?ids=["1","2"]&top_n=10&active=true

# 响应：{"records": [...], "count": N}`}
          />
          <p className="mt-2">
            触发请求体上限 1MB（可配置 <code>DATASAIL_MAX_TRIGGER_BODY_BYTES</code>，0 = 不限），
            超限返回 <code>413 Payload Too Large</code>。
          </p>
        </Card>
        <Card id="card-api-openapi" title="OpenAPI 文档与在线调试台">
          <p className="mb-2">
            每个已发布版本自动生成 OpenAPI 3.0 文档（参数 schema 来自开始节点声明，示例值来自参数默认值，
            响应 schema 来自输出节点字段），可直接导入 Postman / 生成 SDK：
          </p>
          <CodeBlock
            label="curl · bash"
            code={`# OpenAPI 文档（API Key 或登录态均可访问，不占限流额度）：
curl http://127.0.0.1:8000/api/open/1/v1/openapi.json \\
  -H "Authorization: Bearer <你的 Key>"`}
          />
          <p>
            不想写 curl？「API Key」页每行 Key 有「调试」按钮（或顶部「打开调试台」）：
            参数表单由 openapi.json 自动生成并预填默认值，一键真实调用开放端口，展示
            状态 / 耗时 / 行数 / 响应 JSON，可复制 curl；留空 Key 则用当前登录态调用，下方附调用历史。
          </p>
        </Card>
        <Card id="card-api-langs" title="调试台多语言调用示例（curl / Python / JavaScript）">
          <p className="mb-2">
            调试台示例区按<b className="text-[var(--text)]">三种语言 tab</b> 展示同一调用的完整写法，
            接入方照着复制即可，无需自行翻译鉴权头与异步语法：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>curl</b>：默认 tab，与旧版输出逐字符一致。</li>
            <li><b>Python（requests）</b>：带 <code>timeout</code> 与 <code>params=</code>，鉴权头用 <code>X-API-Key</code>。</li>
            <li><b>JavaScript（fetch）</b>：带 <code>await</code> + <code>.then/.catch</code> 完整异步写法，鉴权头同样用 <code>X-API-Key</code>。</li>
          </ul>
          <p>每个 tab 有独立复制按钮，互不干扰。</p>
        </Card>
        <Card id="card-api-paging" title="分页 / 流式 / CSV 导出">
          <p className="mb-2">
            输出为记录列表时，请求可带 <code>?page=2&amp;page_size=10</code> 分页取数，
            响应 <code>meta</code> 会返回 <code>total / page / page_size</code>，
            当页 <code>count</code> 为实际返回条数。不带分页参数时行为与旧版完全一致。
          </p>
          <p className="mb-2">
            大结果集（超过 1 万行）请用 <code>?stream=1</code>：响应
            <code> Transfer-Encoding: chunked</code> 流式输出，超 1 万行截断并在
            <code> meta</code> 返回 <code>total / truncated / truncated_at</code> 提示；
            <code> stream</code> 与 <code>page/page_size</code> 互斥（同时传返回 400），
            全量数据可配合 <code>?format=csv</code> 导出（CSV 同受 1 万行上限保护，超限时响应头
            <code> X-DataSail-Truncated</code> 提示）。
          </p>
          <p className="mb-2">
            只需部分列时可用 <code>?fields=列1,列2</code>（逗号分隔，POST/GET 均可）裁剪
            JSON 响应记录的字段——只保留指定列，未知列名自动忽略、不影响
            <code> meta</code> 分页信息与 CSV/chart 导出；不传时返回全量字段。
          </p>
          <CodeBlock
            label="curl · bash"
            code={`# 分页（POST/GET 均可）：
curl -X POST "http://127.0.0.1:8000/api/open/1/v1?page=2&page_size=20" \\\\
  -H "Authorization: Bearer ***" -d '{"status": "PAID"}'
# → meta: {"total": 137, "page": 2, "page_size": 20}

# 大结果集：流式输出（超 1 万行截断，meta 提示 total/truncated/truncated_at）：
curl "http://127.0.0.1:8000/api/open/1/v1?status=PAID&stream=1" \\\\
  -H "Authorization: Bearer ***"

# CSV 导出（表头 = 输出字段，Excel 可直接打开；同受行数上限保护）：
curl "http://127.0.0.1:8000/api/open/1/v1?status=PAID&format=csv" \\\\
  -H "Authorization: Bearer ***" -o orders.csv
# 或用请求头：-H "Accept: text/csv"`}
          />
        </Card>
        <Card id="card-api-chart" title="图表导出（?format=chart）">
          <p className="mb-2">
            流程最终输出为「图表」节点时，请求带 <code>?format=chart</code>
            （POST/GET 均可），响应 <code>result</code> 为图表配置 JSON：
            类型 / X 轴值与系列数值均已按配置聚合好，前端拿到即可直接渲染（如 ECharts），无需再算。
          </p>
          <CodeBlock
            label="curl · bash"
            code={`# 图表配置 JSON（聚合结果，可直接喂给前端图表库）：
curl "http://127.0.0.1:8000/api/open/1/v1?format=chart" \\
  -H "Authorization: Bearer ***"

# → result: {
#     "type": "bar",
#     "x": "city",
#     "x_values": ["Beijing", "Shanghai"],
#     "series": [{"field": "total", "label": "销售额", "values": [2230.0, 300.0]}]
#   }`}
          />
        </Card>
        <Card id="card-api-history" title="运行历史（监控）">
          <p className="mb-2">
            每次开放端口调用与画布「试运行」都会写入运行历史（参数只记名称不记值），
            在流程编辑器工具栏点「调用记录」即可查看：时间 / 来源 / 版本 / 状态 / 耗时 / 行数 / 错误，
            限流拒绝与执行失败也会记录，方便排查线上问题。
          </p>
          <p>
            每条成功记录可点「与上次对比」查看两次运行结果的差异：新增（绿）/ 删除（红）/ 修改（黄）逐行高亮，
            顶部汇总「+N / -N / 改 N 行」，用于数据对账与监控数据变化（如昨日销量 vs 今日）；
            结果超过 1 万行或缺少结果快照（失败/限流运行）时仅提供行数与列统计变化汇总。
          </p>
        </Card>
        <section id="card-api-errors" data-title="错误码" data-sec="sec-api" className="card mb-3 scroll-mt-24 overflow-hidden rounded-xl">
          <div className="flex items-center gap-1.5 px-4 pb-1 pt-3.5">
            <span className="h-3.5 w-1 shrink-0 rounded-full bg-gradient-to-b from-[var(--accent)] to-[var(--accent-dim)]" />
            <h3 className="text-[13px] font-semibold text-[var(--text)]">错误码</h3>
          </div>
          <table className="tbl">
            <thead>
              <tr>
                <th className="w-24">状态码</th>
                <th>含义</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><code>401</code></td>
                <td>Key 无效或已过期</td>
              </tr>
              <tr>
                <td><code>403</code></td>
                <td>Key 作用域不包含该流程</td>
              </tr>
              <tr>
                <td><code>404</code></td>
                <td>流程或版本不存在</td>
              </tr>
              <tr>
                <td><code>429</code></td>
                <td>超过每分钟限流</td>
              </tr>
              <tr>
                <td><code>413</code></td>
                <td>触发请求体超过上限（默认 1MB，可配置 <code>DATASAIL_MAX_TRIGGER_BODY_BYTES</code>，0 = 不限）</td>
              </tr>
              <tr>
                <td><code>422</code></td>
                <td>参数校验失败 / SQL 非只读</td>
              </tr>
            </tbody>
          </table>
          <div className="px-4 pb-3.5 pt-2">
            <p className="mb-2">
              每次调用（含 429 拒绝）响应都带 <b className="text-[#93c5fd]">X-RateLimit-*</b> 响应头，
              调用方无需猜测即可感知配额与重试时机：
            </p>
            <ul className="mb-2 list-disc space-y-1 pl-4">
              <li><code>X-RateLimit-Limit</code>：每分钟配额（调用方 API Key 的限流值；不限流 Key 不带）</li>
              <li><code>X-RateLimit-Remaining</code>：本分钟剩余额度（429 时为 0）</li>
              <li>
                <code>Retry-After</code>：仅 429 返回，值为<b className="text-[#93c5fd]">当前限流窗口剩余秒数</b>，
                按此值退避后重试即可，无需猜窗口
              </li>
            </ul>
            <p className="mb-2">退避重试示例（python · requests）：</p>
            <CodeBlock
              label="python · requests"
              code={`import time
import requests

URL = "https://你的域名/api/open/<flow_id>/v1"
H = {"Authorization": "Bearer <API Key>"}
payload = {...}

r = requests.post(URL, json=payload, headers=H, timeout=60)

if r.status_code == 429:
    # Retry-After = 当前限流窗口剩余秒数，按此退避后重试
    time.sleep(int(r.headers["Retry-After"]))
    r = requests.post(URL, json=payload, headers=H, timeout=60)

assert r.status_code == 200
# 成功响应同样带配额信息（随时可感知剩余额度）：
#   X-RateLimit-Limit: 60
#   X-RateLimit-Remaining: 59`}
            />
          </div>
        </section>

        {/* Webhook 触发与验签 */}
        <SectionHeading id="sec-webhook" no="06" title="Webhook 触发与验签" />
        <Card id="card-webhook-trigger" title="生成与调用">
          <p className="mb-2">
            流程发布后，在编辑器「运行」功能区点 <b className="text-[#93c5fd]">Webhook</b> 生成一个无需鉴权的
            <b className="text-[#93c5fd]"> 触发地址</b>：任何系统 <code>POST</code> 该地址即可触发本流程
            「最新已发布版本」运行，请求体即流程参数（适合对接第三方系统、脚本、低代码平台）。
          </p>
          <p className="mb-2">
            生成时自动同时生成一个<b className="text-[#93c5fd]"> 投递签名密钥</b>（也可后续单独「轮换」或「撤销」）；
            密钥明文<b className="text-[#fca5a5]">仅生成/轮换时显示一次</b>，库中加密存储，状态接口只返回前缀。
            撤销密钥后投递恢复为无签名，行为与旧版完全一致（向后兼容）。
          </p>
          <CodeBlock
            label="curl · bash"
            code={`# 触发运行（请求体 = 流程参数）：
curl -X POST https://你的域名/api/webhook/<token> \\\\
  -H "Content-Type: application/json" \\\\
  -d '{"status": "PAID", "min_amount": 100}'

# 响应：{"output": {...}, "duration_ms": N}
# 配置签名密钥后，响应额外带两个头：
#   X-DataSail-Signature: sha256=<hex>
#   X-DataSail-Timestamp: <Unix 秒>
# 用 -i 可查看响应头：curl -i -X POST ...`}
          />
        </Card>
        <Card id="card-webhook-signature" title="投递签名（HMAC-SHA256）">
          <p className="mb-2">
            配置签名密钥后，每次<b className="text-[#93c5fd]">成功投递</b>的响应都带两个头，供调用方验证
            「响应确实来自 DataSail、内容未被篡改、且不是重放的旧响应」：
          </p>
          <ul className="mb-2 list-disc space-y-1 pl-4">
            <li><code>X-DataSail-Timestamp</code>：Unix 秒级时间戳（响应生成时刻）</li>
            <li>
              <code>X-DataSail-Signature: sha256=&lt;hex&gt;</code>：
              HMAC-SHA256 签名，<b>签名输入 = str(timestamp) + "." + 响应体原始字节</b>（UTF-8，按收到/发出的字节原样计算）
            </li>
          </ul>
          <p className="mb-2">
            验签必须两步都过：① 时间戳在 5 分钟窗口内（<code>|now - ts| ≤ 300s</code>，防重放）；
            ② 用共享密钥按同式重算签名并与响应头比对（防篡改/来源伪造）。窗口外的旧响应即使签名正确也一律拒绝。
          </p>
          <Callout kind="warn" title="密钥安全" id="callout-secret">
            密钥等价于信任凭证：泄露后任何持有者都能伪造可验签通过的响应。发现泄露请立即在 Webhook
            弹窗点「轮换」（旧密钥即刻失效）；不用的 Webhook 及时「撤销」。
          </Callout>
        </Card>
        <Card id="card-webhook-verify" title="消费方验签示例">
          <CodeBlock
            label="python · requests"
            code={`import hashlib, hmac, time
import requests

URL = "https://你的域名/api/webhook/<token>"
SECRET = "<创建 Webhook 时返回的签名密钥>"

r = requests.post(URL, json={"status": "PAID"}, timeout=60)
assert r.status_code == 200

# ① 时间戳窗口：5 分钟内才继续（防重放）
ts = int(r.headers["X-DataSail-Timestamp"])
assert abs(time.time() - ts) <= 300, "响应时间戳超出窗口，疑似重放"

# ② 重算签名：str(ts) + "." + 响应体原始字节
expected = "sha256=" + hmac.new(
    SECRET.encode(),
    f"{ts}.".encode() + r.content,   # r.content 为收到的原始字节
    hashlib.sha256,
).hexdigest()
assert hmac.compare_digest(r.headers["X-DataSail-Signature"], expected), "验签失败"

data = r.json()  # 验签通过后才可信
print(data["output"])`}
          />
          <CodeBlock
            label="bash · openssl"
            code={`# 验签（先取响应头与响应体原文）：
TS=$(curl -s -D - -o body.json -X POST "$URL" -H 'Content-Type: application/json' -d '{"status":"PAID"}' | grep -i x-datasail-timestamp | tr -d '\\r' | awk '{print $2}')
SIG=$(curl -s -D - -o /dev/null -X POST "$URL" -H 'Content-Type: application/json' -d '{"status":"PAID"}' | grep -i x-datasail-signature | tr -d '\\r' | awk '{print $2}')
# 窗口校验：$TS 需在当前时间 ±300s 内
EXPECTED="sha256=$(printf '%s.' "$TS" | cat - body.json | openssl dgst -sha256 -hmac "$SECRET" | awk '{print $2}')"
[ "$SIG" = "$EXPECTED" ] && echo "验签通过" || echo "验签失败"`}
          />
        </Card>

        {/* API Key */}
        <SectionHeading id="sec-apikey" no="07" title="API Key" />
        <Card id="card-key-isolation" title="与登录态完全隔离">
          <p className="mb-2">
            Key 与账号系统独立：调用方不需要账号，只拿 Key 就能调你的数据端口。
            Key 支持：作用域（绑定单个流程）、过期时间、每分钟限流、启停控制。
          </p>
          <p>
            列表可见每个 Key 的最近使用时间（未使用显示「从未使用」），
            便于清理长期不用的僵尸 Key。
          </p>
          <p>
            Key 疑似泄露时请用「轮换」而非删了重建：同一条记录换新密钥体，
            旧 Key 立即失效，作用域/限流/过期配置与使用审计全部保留。
          </p>
          <p>
            请求头格式：<code>Authorization: Bearer ds_liv...</code>（与登录 JWT 同字段，后端按 Key 前缀分流）。
          </p>
        </Card>
        <Callout kind="warn" title="明文只显示一次" id="callout-key-once" sec="sec-apikey">
          Key 明文仅创建时显示一次，库中只存 sha256 哈希。请立即复制保存。
        </Callout>

        {/* 思维链示例 */}
        <SectionHeading id="sec-benchmark" no="08" title="基准验证：加长版数据库思维链（思维导图）" />
        <p data-sec="sec-benchmark" className="mb-2 text-[13px] leading-relaxed text-[var(--text-2)]">
          用一条横跨 6 层、18 节点的「电商经营分析」思维链验证平台能力。节点按依赖分层自动布局，
          任何一层都不重叠——这正是自然语言自动生成流程时要求的「有条理」。
        </p>
        <div id="bench-map" data-title="思维导图" data-sec="sec-benchmark" className="scroll-mt-24">
          <MindMap
            root={<MindNode label="电商经营分析" sub="思维链根节点" color="#a78bfa" />}
            children={[
              <div key="a">
                <MindNode label="订单明细" sub="数据查询 · 订单表" color="#3b82f6" />
                <MindNode label="按状态过滤" sub="transform · filter" color="#22c55e" />
                <MindNode label="订单月度聚合" sub="transform · aggregate" color="#22c55e" />
              </div>,
              <div key="b">
                <MindNode label="商品目录" sub="数据查询 · 商品表" color="#3b82f6" />
                <MindNode label="类目映射" sub="transform · map" color="#22c55e" />
                <MindNode label="订单 × 商品" sub="join · 商品维度" color="#06b6d4" />
              </div>,
              <div key="c">
                <MindNode label="用户画像" sub="数据查询 · 用户表" color="#3b82f6" />
                <MindNode label="高价值用户" sub="transform · filter" color="#22c55e" />
                <MindNode label="订单 × 用户" sub="join · 用户维度" color="#06b6d4" />
                <MindNode label="毛利与折扣计算" sub="script · 顺序求值" color="#84cc16" />
              </div>,
              <div key="d">
                <MindNode label="销售额分层" sub="transform · aggregate" color="#22c55e" />
                <MindNode label="≥ 阈值？" sub="branch · 条件路由" color="#f59e0b" />
              </div>,
              <div key="e">
                <MindNode label="重点商品清单" sub="是 分支" color="#10b981" />
                <MindNode label="潜力商品清单" sub="否 分支" color="#ef4444" />
                <MindNode label="合并两路" sub="union · 集合运算" color="#14b8a6" />
              </div>,
              <div key="f">
                <MindNode label="按销售额排序" sub="transform · sort" color="#22c55e" />
                <MindNode label="Top N 输出" sub="output · JSON 响应" color="#a78bfa" />
              </div>,
            ]}
          />
        </div>
        <Card id="card-bench-steps" title="用平台搭建该思维链">
          <p>
            1. 建 3 个数据源查询节点（订单 / 商品 / 用户表），各接过滤、聚合、映射。<br />
            2. 两个 join 节点按配置引用上游（订单×商品、订单×用户）。<br />
            3. script 节点顺序计算毛利、折扣后金额；branch 按销售额阈值分「重点/潜力」。<br />
            4. union 合并两路 → sort 排序 → output 输出。<br />
            5. 试运行验证每个节点中间输出 → 发布 v1 → 建 Key 开放给业务方调用。
          </p>
          <p className="mt-1 text-xs text-[var(--text-3)]">
            一键示例：<code>examples/ecommerce/seed.py</code>（建表+数据）→ <code>examples/ecommerce/setup_demo.py</code>（建流程+发布+建 Key）
          </p>
        </Card>

        {/* 编辑体验 */}
        <SectionHeading id="sec-interact" no="09" title="编辑体验" />
        <Card id="card-ix-ribbon" title="功能区：工具分类摆放（Office/WPS 风格）">
          <p>
            编辑器顶部按「文件 / 编辑 / 运行 / 视图 / 数据」分类摆放工具，不再把所有按钮堆在一行：
            <code>文件</code>＝保存 / 另存为副本 / 导出 JSON / 归档 / 删除；
            <code>编辑</code>＝撤销 / 重做 / 自动整理 / 删除选中；
            <code>运行</code>＝试运行 / 发布 / 调用记录 / 定时任务；
            <code>视图</code>＝可视化/JSON 模式切换与节点库、属性面板、小地图开关；
            <code>数据</code>＝字段字典 / 数据源管理。
            进入编辑器后顶部导航标签自动隐藏（沉浸式编辑），返回列表或切换页面仍有未保存提醒。
          </p>
        </Card>
        <Card id="card-ix-undo" title="撤销 / 重做">
          <p>
            <code>Ctrl/Cmd+Z</code> 撤销、<code>Ctrl/Cmd+Shift+Z</code>（或
            <code>Ctrl/Cmd+Y</code>）重做，也可在「编辑」功能区点按钮。添加节点、连线、
            拖动位置、删除、属性修改均可撤销（最多 60 步）。
          </p>
        </Card>
        <Card id="card-ix-gesture" title="画布手势（触控板 / 鼠标）">
          <p>
            触控板：<strong className="text-[var(--text)]">双指上下左右滑动</strong>＝平移画布（跟手），
            <strong className="text-[var(--text)]">双指捏合</strong>＝缩放；
            鼠标：<strong className="text-[var(--text)]">按住左键拖动</strong>＝平移，<strong className="text-[var(--text)]">Ctrl+滚轮</strong>＝缩放。
            点击右下角<b className="text-[var(--text)]">小地图</b>任意位置可直接跳转到对应区域。
          </p>
        </Card>
        <Card id="card-ix-dict" title="字段字典（字段太多不糊涂）">
          <p>
            在「数据」功能区打开<b className="text-[var(--text)]">字段字典</b>，给每个字段登记中文名/业务含义（如
            <code>order_id</code> → 订单ID）。登记后三处可见：试运行结果<b className="text-[var(--text)]">表头</b>直接显示中文名（原文小字在下）、
            画布<b className="text-[var(--text)]">属性面板</b>显示当前节点用到的字段备注、节点编辑时底部有「字段字典」入口。
            字典随流程 DSL 一起保存，发布版本同样携带。
          </p>
        </Card>
        <Card id="card-ix-notes" title="备注与多行文本">
          <p>
            流程备注栏：鼠标<b className="text-[var(--text)]">悬停</b>查看全文，<b className="text-[var(--text)]">点击</b>弹出多行编辑框，不占用画布空间。
          </p>
        </Card>
        <Card id="card-ix-freeze" title="结果表首列冻结（横向滚动锁定行身份）">
          <p>
            结果列多、需要横向滚动时，首列（行身份列）默认<b className="text-[var(--text)]">自动冻结</b>在左侧
            （可见列 ≥ 6 且表格宽度超过容器时才冻结），滚动查看后几列也能对照首列确定行身份；
            汇总行首列同步吸左，冻结列不参与列拖拽调整。隐藏首列、列数不足或表未溢出时自动解除冻结。
          </p>
        </Card>

        {/* 导入导出与分享 */}
        <SectionHeading id="sec-share" no="10" title="导入导出与分享" />
        <Card id="card-share-export" title="导出 / 导入（跨环境迁移）">
          <p>
            流程列表卡片菜单或编辑器「文件」功能区点<b className="text-[var(--text)]">导出</b>，下载 <code>.flow.json</code>
            流程包：内含完整 DSL、<b className="text-[var(--text)]">字段字典</b>、<b className="text-[var(--text)]">备注</b>与<b className="text-[var(--text)]">版本说明</b>。
            在目标环境（如生产服务器）点<b className="text-[var(--text)]">导入</b>即可创建新流程：名称冲突自动加后缀，
            数据源引用若目标环境不可见会自动置空（导入后重新选择即可），DSL 完整性在导入时重新校验。
          </p>
        </Card>
        <Card id="card-share-link" title="只读分享链接（团队复用）">
          <p>
            编辑器「文件」功能区或列表菜单点<b className="text-[var(--text)]">分享链接</b>，生成一个<b className="text-[var(--text)]">只读</b>链接：
            任何人打开都能查看流程结构（数据源引用与敏感配置自动隐藏），默认 <b className="text-[var(--text)]">7 天</b>有效，
            可随时撤销或重新生成（旧链接立即失效）。对方登录后可在分享页点「复制为我的流程」一键导入。
          </p>
        </Card>
        <Card id="card-share-qr" title="分享二维码（扫码即看，分享移动化）">
          <p className="mb-2">
            生成分享链接后，分享弹窗内展示<b className="text-[var(--text)]">二维码</b>区块——手机扫码直达分享页，
            无需手动复制粘贴长链接；撤销或重新生成后二维码自动随最新链接刷新：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>分享弹窗内 112px 小码 + 分享页标题栏「二维码」按钮可弹出 240px 放大码（现场演示/大屏展示用）。</li>
            <li>二维码内容为分享页地址（<code>/#/share/&#123;token&#125;</code>），扫码即开；设了访问码的分享，二维码仍只含页面地址，访问码闸门不变。</li>
          </ul>
        </Card>
        <Card id="card-share-mobile" title="分享页移动端适配">
          <p>
            分享页针对手机屏幕（375px 起）做了适配渲染，手机上打开分享链接即可正常查看流程结构并操作，
            配合分享二维码形成「电脑生成 → 手机扫码查看」的完整移动化闭环。
          </p>
        </Card>
        <Card id="card-share-testcases" title="测试用例集导出 / 导入（回归资产迁移）">
          <p className="mb-2">
            测试用例（参数集 + 期望输出）是重要的回归资产。编辑器功能区「测试用例」弹窗提供
            <b className="text-[var(--text)]">导出 JSON</b> 与<b className="text-[var(--text)]">导入 JSON</b>：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>导出下载 <code>&#123;流程名&#125;_&#123;时间戳&#125;_testcases.json</code>（<code>schema_version: 1</code>，剥离实例态字段），可用于备份或跨实例迁移。</li>
            <li>导入按<b className="text-[var(--text)]">用例名 upsert 覆盖更新</b>（参数一致则值不变）；非法单条跳过并记录原因，不阻断整批。</li>
            <li>导入完成后提示成功 N / 跳过 M / 失败 K 并刷新用例列表。</li>
          </ul>
        </Card>

        {/* 账号与安全 */}
        <SectionHeading id="sec-account" no="11" title="账号与安全" />
        <Card id="card-acct-force2fa" title="强制 2FA 策略（管理员开关）">
          <p className="mb-2">
            企业安全场景可要求全员绑定两步验证。设置页 → 安全由<b className="text-[var(--text)]">管理员开启「强制两步验证」</b>
            （默认关闭；该设置仅管理员可读写）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>开启后，未绑定两步验证的用户登录时不再直接放行——返回 <code>403 2fa_required</code>，
            登录页自动切换为<b className="text-[var(--text)]">绑定引导流程</b>（发放 5 分钟有效的绑定专用临时票据，仅绑定接口接受，绑定完成立即失效）。</li>
            <li>绑定完成后重新登录走正常 TOTP 验证；普通用户在设置页可见「系统要求开启两步验证」提示条，用户管理页显示每位用户的 2FA 状态徽标。</li>
          </ul>
        </Card>
        <Card id="card-acct-recovery" title="2FA 恢复码（丢失验证器的自助兜底）">
          <p className="mb-2">
            启用两步验证后，设置页「两步验证」卡片内可生成 <b className="text-[var(--text)]">8 个一次性恢复码</b>
            （<code>xxxx-xxxx</code> 格式，剔除 0/O/1/I 易混淆字符）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>验证器 App 不可用时，登录页可用恢复码代替验证码；<b>一个恢复码只能用一次</b>，用后即作废。</li>
            <li>明文<b>仅生成时展示一次</b>，库中只存哈希；重新生成会整体作废旧码，解绑两步验证时恢复码一并作废。</li>
            <li>建议生成后立即保存到密码管理器——这是手机丢失/验证器重置后不依赖管理员的唯一自助通道。</li>
          </ul>
        </Card>
        <Card id="card-acct-admin-reset" title="管理员清 2FA（安全兜底）">
          <p className="mb-2">
            用户丢失验证器且恢复码也用尽时，管理员在用户管理页对应行点<b className="text-[var(--text)]">重置两步验证</b>
            （仅 2FA 已启用的用户显示；二次确认需输入目标用户名）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>效果：清除该用户的两步验证绑定 + 注销其全部登录会话（已签发 token 立即失效），下次登录只需密码，之后可重新绑定。</li>
            <li>与强制 2FA 的交互：若系统已开启「强制两步验证」，重置后该用户下次登录会<b>再次被引导绑定</b>——管理员重置只是恢复通道，不是免绑通道。</li>
          </ul>
        </Card>
        <Card id="card-acct-batch-import" title="用户批量导入（CSV 建号 + 一次性密码）">
          <p className="mb-2">
            团队规模化建号不用逐条填表单：用户管理页页头<b className="text-[var(--text)]">批量导入</b>按钮（仅管理员可见）→
            弹窗粘贴 CSV（<code>用户名,昵称,是否管理员</code> 每行一条，容忍空行与中文逗号）→ 逐行预览（错误行红色高亮）→ 确认导入：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>未填密码的行自动生成<b>随机一次性密码</b>，明文仅导入结果弹窗展示一次（可逐账号复制），落库只存哈希；此类账号首次登录强制改密。</li>
            <li>单行失败不阻断整批：结果提示成功 N / 失败 M 及逐行原因；批内重名先到先建、后到行报「用户名已存在」。</li>
          </ul>
        </Card>

        {/* 调度与日历 */}
        <SectionHeading id="sec-schedule" no="12" title="调度与日历" />
        <Card id="card-sched-skip" title="跳过下一次运行（维护窗口 / 节假日）">
          <p className="mb-2">
            临时想跳过最近一次定时触发而不改动排程（维护窗口、节假日）？调度列表「下次运行」列提供行内
            <b className="text-[var(--text)]">跳过下次 / 取消跳过</b>按钮，跳过状态以 <code>⏭</code> 徽标标识：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>到期自动消费：跳过本次触发、自动清除标记并按原排程推进，同时发站内通知（不推外部渠道）。</li>
            <li>手动「立即运行」<b>不消费</b>标记；修改 cron 或停用再启用也<b>不清除</b>标记——语义恒指向下一次 cron 触发。</li>
          </ul>
        </Card>
        <Card id="card-sched-calendar" title="调度日历视图（月历纵览）">
          <p className="mb-2">
            调度页顶部「列表 / 日历」切换（选择记忆在本地，刷新保持）。日历视图按月展示
            <b>哪天跑了哪些调度、成败如何、下次运行落在哪天</b>：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>周一~周日中文列头、今日高亮；格子内调度徽标色点 + 名称，点击直接打开对应运行详情。</li>
            <li>格子小字显示当日运行次数与成功率，下次运行日期有落点标识；支持跨月翻页与「回到本月」。</li>
          </ul>
        </Card>

        {/* 通知中心 */}
        <SectionHeading id="sec-notify" no="13" title="通知中心" />
        <Card id="card-notify-sound" title="声音与类型开关">
          <p className="mb-2">
            关键事件（调度失败等）到达时，通知中心抽屉底部提供<b className="text-[var(--text)]">声音提示</b>开关
            （默认开启，即时生效并持久化）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>新通知到达会响一声双音提示（Web Audio 本地合成，无外部资源）；关掉后静默。</li>
            <li>首次登录/刷新页面时<b>重放的历史通知不响</b>，已读与清理也不触发——只对真正「新到达」的事件发声。</li>
            <li>通知中心还可按<b>类型开关</b>（如调度失败、订阅流程等）：关闭的类型既不弹窗也不响铃。</li>
          </ul>
        </Card>
        <Card id="card-notify-test" title="发送测试通知（验证渠道可达性）">
          <p>
            配置了 Webhook / 企微 / 钉钉等告警渠道后，设置页「告警推送」卡片点
            <b className="text-[var(--text)]">发送测试通知</b>即可验证「真的能收到」：按当前生效渠道逐条推送
            「DataSail 测试通知」并返回逐渠道 ok / skipped / error 结果——坏地址、4xx/5xx 都会如实判失败，
            未配置任何渠道时按钮禁用并提示。
          </p>
        </Card>

        {/* 流程管理与统计 */}
        <SectionHeading id="sec-flowmgmt" no="14" title="流程管理与统计" />
        <Card id="card-flow-stats" title="流程运行统计（健康度洞察）">
          <p className="mb-2">
            流程卡片/列表行「统计」入口打开右侧抽屉，按流程维度查看运行健康度（仅打开时拉取，列表页零额外请求）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>摘要：总运行次数 / 成功率 / 平均耗时；状态分布：成功、失败、限流、取消各占多少。</li>
            <li>最近 N 次状态点阵（默认 10 次，最多 50）：绿=成功、红=失败、黄=限流、灰=其他，走势一目了然。</li>
            <li>可按来源过滤（开放 API / 调试 / 定时 / Webhook / 分享），并可一键跳转监控页查看明细。</li>
          </ul>
        </Card>
        <Card id="card-flow-tags" title="流程标签管理（全量治理）">
          <p className="mb-2">
            标签散落在各流程上？标签筛选条旁<b className="text-[var(--text)]">齿轮入口</b>打开管理弹窗
            （管理员看全量标签，普通用户看自己的）：
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>全量标签清单：标签名 + 关联流程数，一眼看到哪些标签在用、哪些已废弃。</li>
            <li>行内<b>重命名</b>：同名异写一键合并去重（受影响流程数即时反馈）；<b>删除</b>：danger 二次确认后全局清理。</li>
            <li>操作完成后清单、流程列表与筛选条同步刷新。</li>
          </ul>
        </Card>

        {/* 常见问题 */}
        <SectionHeading id="sec-faq" no="15" title="常见问题" />
        <Card id="card-faq-layout" title="Q：节点位置乱/重叠怎么办？">
          <p>
            打开流程时自动检测重叠并整理；也可点画布右上角「自动整理」按拓扑分层排布（同级节点纵向排布、
            超高自动并排折行，任何节点不重叠）。JSON 导入或加载无坐标的流程时同样会自动整理。
          </p>
        </Card>
        <Card id="card-faq-save" title="Q：没保存就离开会丢吗？">
          <p>不会无声丢失：有未保存修改时，返回/切换页面/关闭窗口都会弹确认提醒。</p>
        </Card>
        <Card id="card-faq-manage" title="Q：流程很多怎么管理？">
          <p>流程卡右上角菜单：复制为副本 / 重命名 / 归档 / 删除；筛选支持全部 / 已发布 / 草稿 / 归档。</p>
        </Card>
        <Card id="card-faq-file-update" title="Q：Excel/CSV 数据文件内容更新了怎么办？">
          <p>
            文件资产页支持「重命名」与「替换上传」（Run50-B）：数据内容更新（如每日新增订单的 CSV）直接选新文件
            「替换」即可——文件 id 不变、引用它的流程无需改动，下次运行时自动用新数据；「重命名」只改展示名，
            扩展名须与原文件一致（换后缀会改变解析方式，后端会拦截）。
          </p>
        </Card>

        {/* 部署与运维 */}
        <SectionHeading id="sec-deploy" no="16" title="部署与运维" />
        <Card id="card-deploy-quickstart" title="快速部署（Docker Compose）">
          <ol className="list-decimal space-y-1 pl-4">
            <li>仓库根目录执行 <code>docker compose up -d</code>：自动拉起 5 个服务（postgres / redis / backend / worker / frontend），镜像支持 linux/amd64 + arm64 双架构（飞牛OS 等 NAS 通用）。</li>
            <li>浏览器打开 <code>http://localhost:8080</code>（前端入口，host 端口可在 compose 中调整）。</li>
            <li>首次登录默认账号 <code>admin / admin123</code>（可用 <code>DATASAIL_ADMIN_USERNAME / DATASAIL_ADMIN_PASSWORD</code> 覆盖）。</li>
            <li><b className="text-[#93c5fd]">首次登录请修改默认密码</b>（设置页 → 安全）。</li>
          </ol>
          <p className="mt-2">
            数据持久化：PostgreSQL 数据在 <code>pgdata</code> 卷、日志在 <code>applogs</code> 卷，容器重建不丢。
            多架构构建与 NAS 部署细节见仓库 <code>docs/build-docker.md</code>。
          </p>
        </Card>
        <Card id="card-deploy-config" title="关键环境变量（DATASAIL_ 前缀，.env 或 compose environment 注入）">
          <table className="tbl">
            <thead>
              <tr>
                <th className="w-48">变量</th>
                <th>默认值 / 说明</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><code>DATASAIL_DATABASE_URL</code></td>
                <td>元数据库连接串：本地默认 SQLite，生产用 PostgreSQL（compose 已内置 postgres 服务）</td>
              </tr>
              <tr>
                <td><code>DATASAIL_JWT_SECRET</code></td>
                <td>登录令牌签名密钥，生产务必改为随机长串</td>
              </tr>
              <tr>
                <td><code>DATASAIL_SECRET_KEY</code></td>
                <td>Fernet 密钥（加密数据源密码）。留空则自动生成并持久化到 <code>backend/.secret_key</code>——生产建议显式设置，backend 与 worker 共用同一把（见下方备份卡警告）</td>
              </tr>
              <tr>
                <td><code>DATASAIL_REDIS_URL</code></td>
                <td>Celery broker + 限流计数，compose 已内置 redis 服务</td>
              </tr>
              <tr>
                <td><code>DATASAIL_CORS_ORIGINS</code></td>
                <td>逗号分隔的允许来源；留空 = "*"（开发默认），生产务必设置</td>
              </tr>
              <tr>
                <td><code>DATASAIL_UPDATE_URL</code></td>
                <td>更新检查源（指向自托管 updates.json），配置后「关于 → 检查更新」可用</td>
              </tr>
              <tr>
                <td><code>DATASAIL_ADMIN_USERNAME / DATASAIL_ADMIN_PASSWORD</code></td>
                <td>首次启动自动创建的默认管理员（默认 admin / admin123）</td>
              </tr>
            </tbody>
          </table>
          <p className="mt-2 text-xs text-[var(--text-3)]">
            新增变量随版本演进：完整清单以 <code>backend/app/config.py</code> 与仓库 docs 为准（另有
            <code>DATASAIL_MAX_STREAM_ROWS</code>、<code>AI_BASE_URL / AI_API_KEY / AI_MODEL</code> 等可选配置）。
          </p>
        </Card>
        <Card id="card-deploy-backup" title="备份 / 恢复">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b className="text-[var(--text)]">数据库层（最可靠）</b>：compose 部署的数据全在 PostgreSQL <code>pgdata</code> 卷——用 <code>pg_dump</code> 导出或直接备份卷；恢复即重建空库后 <code>psql</code> 导入。</li>
            <li><b className="text-[var(--text)]">单流程迁移</b>：流程列表「导出 .flow.json」→ 目标环境「导入」，可跨环境搬流程（见本页「导入导出与分享」）。</li>
            <li><b className="text-[var(--text)]">应用内全量备份/恢复（v1.1.x 起）</b>：设置页将提供「数据备份/恢复」一键导出导入（流程 + 数据源 + 定时任务），随版本提供。</li>
          </ul>
          <Callout kind="warn" title="密钥持久化（重要）">
            数据源密码用 <code>DATASAIL_SECRET_KEY</code> 加密保存；未显式设置时系统自动生成并写入
            <code>backend/.secret_key</code>（容器内 /app/.secret_key）。若容器重建丢失该文件，已保存的数据源密码将
            永久无法解密——生产环境务必在 .env 显式设置 <code>DATASAIL_SECRET_KEY</code>，且 backend 与 worker
            两个服务共用同一把。
          </Callout>
        </Card>
        <Card id="card-deploy-ops" title="运维基本盘：日志 / 健康检查 / 状态判断">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b className="text-[var(--text)]">日志</b>：落盘 <code>backend/logs/app.log</code>（容器内 /app/logs/app.log，applogs 卷持久化），单文件 5MB 轮转、保留 3 份（app.log.1/2/3），长期运行不会撑爆磁盘；<code>docker compose logs -f backend</code> 实时查看。</li>
            <li><b className="text-[var(--text)]">健康检查</b>：<code>GET /api/health</code> 返回 <code>{'{"status": "ok"}'}</code>；compose 已内置 healthcheck，容器异常会自动标记 unhealthy。</li>
            <li><b className="text-[var(--text)]">状态判断</b>：<code>docker compose ps</code> 查看 5 个服务状态；<code>docker compose restart backend</code> 单独重启后端。</li>
            <li><b className="text-[var(--text)]">运行历史保留</b>：监控页「清理历史」可手动清理（保留最近 N 条，默认 100），避免运行表无限膨胀；自动保留窗口随版本演进。</li>
            <li><b className="text-[var(--text)]">版本与更新</b>：配置 <code>DATASAIL_UPDATE_URL</code> 后，顶部导航「关于 → 检查更新」可查新版本；升级流程见仓库 <code>docs/update.md</code>。</li>
          </ul>
          <p className="mt-2 text-xs text-[var(--text-3)]">
            桌面端（Tauri）构建指南见仓库 <code>docs/build-linux.md</code>（deb / AppImage / rpm）与
            <code>docs/build-windows.md</code>（Win10/11）；版本号规范见 <code>docs/versioning.md</code>。
          </p>
        </Card>
        <Card id="card-deploy-update" title="桌面端自动更新">
          <p>
            桌面应用（Tauri）内置自动更新：发布新版本后，顶部「关于 → 检查更新」可直接
            <b className="text-[var(--text)]">下载并安装</b>新版（带进度显示，完成后提示重启应用），
            不必再手动去 Releases 下载安装包。正式签名构建走 tauri-plugin-updater 从 GitHub Releases 拉取；
            无签名构建（本地调试等）自动降级为「前往下载」手动路径，不会报错。
          </p>
        </Card>

        {/* 表单收集 */}
        <SectionHeading id="sec-collect" no="17" title="表单收集（创建→分享→收集→分析全闭环）" />

        {/* ════════ 快速上手 ════════ */}
        <Card id="collect-quick" title="快速上手（六步跑通第一个表单）">
          <ol className="list-decimal space-y-1.5 pl-4">
            <li><b>创建</b>：进入「表单」页点「新建表单」，在编辑器中从左侧字段库拖入字段（文本/数字/选择/日期等 18 种），右侧属性面板配置 label/必填/范围。</li>
            <li><b>设计</b>：多页表单插入「分节标题」分页符；可启用条件逻辑（当某字段=X 时显示 Y）；支持公式字段（如 数量×单价=总额）自动计算。</li>
            <li><b>发布</b>：编辑器顶部点「发布」将表单从草稿态（draft）转为发布态（published），系统自动生成分享 token。</li>
            <li><b>分享</b>：在表单详情页「分享」tab 创建分享链接，支持公开链接、QR 码、iframe 嵌入、JS SDK 弹窗/内嵌共 5 种分发方式。</li>
            <li><b>收集</b>：受访者打开链接即可填写（无需登录，支持移动端 + PWA 离线填写）；提交后数据进入「回复」列表。</li>
            <li><b>分析</b>：查看每字段分布（select→饼图、number→直方图）、14 天趋势、使用统计面板（使用量/完成率/平均耗时）；支持 CSV/JSON/XLSX 导出。</li>
          </ol>
          <Callout kind="info" title="表单即管道节点" id="callout-form-pipeline" sec="collect-quick">
            表单回复通过 <code>form_source</code> 节点直接进入数据流程（与 SQL/CSV 数据源同级），可 JOIN、transform、chart、notify，无中间导出环节。
          </Callout>
        </Card>

        {/* ════════ 字段与校验 ════════ */}
        <Card id="collect-fields" title="字段类型一览（18 种）">
          <p className="mb-2"><b>基础输入（MVP）</b>：text（单行文本）、textarea（多行文本）、number（数字）、date（日期）、datetime（日期时间）、select（单选下拉）、multiselect（多选）、radio（单选按钮）、checkbox（复选框组）、email（邮箱）、rating（评分）。</p>
          <p className="mb-2"><b>增强输入</b>：file（文件上传）、phone（电话，国际+中国）、url（URL）、id_card（身份证）、address（地址复合字段省市区街道）、signature（画布签名存图）、money（货币，千分位+精度）。</p>
          <p className="mb-2"><b>布局元素（非输入）</b>：section（分节标题/分页符）、divider（分隔线）、description（描述文本，支持 Markdown）、hidden（隐藏字段，预填值/系统注入来源标记）。</p>
          <p><b>计算字段</b>：formula（公式，如 <code>数量*单价</code>，填写时实时计算）、reference（引用字段，从其他表单/数据源拉取下拉选项）。</p>
        </Card>

        <Card id="collect-validation" title="校验规则（字段级）">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>必填/长度/正则</b>：text/textarea 支持 required、max_length、pattern（正则）。</li>
            <li><b>范围/精度</b>：number/money 支持 min/max/step/precision。</li>
            <li><b>选择数量</b>：multiselect/checkbox 支持 min_select/max_select、min_check/max_check。</li>
            <li><b>格式校验</b>：email 走 RFC5322；phone 按 format（intl/cn）；url 按 schemes；id_card 按 country。</li>
            <li><b>条件逻辑</b>：字段 visible 可绑 conditions（当 X=Y 时显示 Z），condition_logic 支持 and/or。</li>
            <li><b>多页校验</b>：按 section 分页后逐页前进/后退，最终提交时全量校验（含跨页条件可见但隐藏的字段——隐藏字段不参与校验）。</li>
          </ul>
        </Card>

        <Card id="collect-sensitive" title="敏感字段与加密存储">
          字段定义中 <code className="text-[var(--text-info)]">config.sensitive: true</code> 时，该字段值用 Fernet（<code>DATASAIL_SECRET_KEY</code>）加密存储：
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>管理员查看与导出时解密原值。</li>
            <li>非 admin 查看/导出时遮蔽为 <code>[ENCRYPTED]</code>，不暴露原文。</li>
            <li>AI 分析（情感/摘要）口径同步：admin 解密参与分析，非 admin 遮蔽后视为无有效文本。</li>
          </ul>
        </Card>

        {/* ════════ 分享与收集 ════════ */}
        <Card id="collect-share" title="五种分发方式">
          <div className="space-y-2">
            <div><b className="text-[var(--text)]">① 公开链接</b>：<code>/form/&#123;token&#125;</code>，无需登录；可设访问码、密码、过期时间、最大回复数。</div>
            <div><b className="text-[var(--text)]">② QR 码</b>：「表单」详情页 / <code>GET /api/forms/&#123;id&#125;/qrcode</code>，支持 png/svg、小中大三种尺寸；未发布表单也可生成（扫码后提示「未发布」）。</div>
            <div><b className="text-[var(--text)]">③ iframe 嵌入</b>：<code>&lt;iframe src=&quot;/form/&#123;token&#125;/embed&quot;&gt;&lt;/iframe&gt;</code>，自适应高度，无品牌头；沙箱运行。</div>
            <div><b className="text-[var(--text)]">④ JS SDK 弹窗/内嵌</b>：引用 <code>/form/&#123;token&#125;/sdk.js</code>，调用 <code>DataSailForm.mount(&#123; selector, mode: &#39;popup&#39;|&#39;inline&#39; &#125;)</code> 即可挂载；提交后父页面收到 <code>ds-form-submitted</code> message。</div>
            <div><b className="text-[var(--text)]">⑤ 离线 PWA</b>：填写页 Service Worker 缓存表单定义，断网时入队本地提交、恢复联网自动幂等重放；4xx（校验失败）不入队。</div>
          </div>
        </Card>

        <Card id="collect-limits" title="限制与安全">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>最大回复数</b>：<code>settings.max_responses</code>（0=无限），达上限后提交返回 <code>410 表单已关闭</code>。</li>
            <li><b>截止时间</b>：<code>settings.deadline</code>（ISO datetime），过期不可填。</li>
            <li><b>频率限制</b>：<code>settings.rate_limit_per_ip</code>（每 IP 每小时上限，0=不限），超限返回 <code>429 + Retry-After</code> 头。</li>
            <li><b>验证码</b>：<code>settings.require_captcha</code> 开启后填写页出示图形验证码，提交时校验。</li>
            <li><b>匿名模式</b>：<code>settings.anonymous_mode</code> 开启后不收集 IP/UA/用户信息；导出时相应列自动移除。</li>
            <li><b>登录态</b>：<code>settings.require_login</code> 开启后需登录；<code>one_response_per_user</code> 限每用户一次。</li>
          </ul>
        </Card>

        {/* ════════ 企业集成 ════════ */}
        <Card id="collect-enterprise" title="企微/飞书通知（Webhook 推送）">
          路径：表单详情 →「推送」tab。支持渠道：<b>wecom（企微群机器人）</b> / <b>feishu（飞书群机器人）</b>。
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>配置 webhook_url + secret（可选）。</li>
            <li>新回复到达时推送卡片消息（含表单标题+提交时间+字段摘要）。</li>
            <li>带 secret 走 HMAC-SHA256 签名，头 <code>X-Webhook-Signature: sha256=...</code>。</li>
            <li>可点「发送测试」验证渠道可达性。</li>
          </ul>
        </Card>

        <Card id="collect-sso" title="企业 SSO / OIDC">
          路径：设置页「SSO 配置」或 <code>/sso-config</code> 页。
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>标准 OIDC 协议：配置授权 URL / token URL / client_id / client_secret / scopes。</li>
            <li>支持多个 SSO 配置，登录页按 config_id 分流。</li>
            <li>SSO 登录成功后账号自动与本地用户关联（按邮箱/用户名匹配或自动创建）。</li>
          </ul>
        </Card>

        <Card id="collect-approval" title="审批流（多级审批）">
          路径：表单详情 →「审批」tab（<code>/forms/:id/approval</code>）。
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>创建审批链（chain），每链多步骤（step），步骤设审批人类型（指定用户/部门主管/发起人）。</li>
            <li>回复提交后按链流转：每步 approve → 下一步；任意一步 reject → 整单 rejected。</li>
            <li>审批状态：pending / approved / rejected，可在回复列表按状态筛选。</li>
            <li>审批人入口：顶部导航「待我审批」（<code>/approvals</code>）。</li>
          </ul>
        </Card>

        <Card id="collect-department" title="部门统计">
          路径：表单详情 →「部门」tab（<code>/forms/:id/departments</code>）。
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>部门树从 SSO 同步（<code>POST /api/departments/sync</code>）或手动管理（CRUD）。</li>
            <li>按部门维度聚合回复量、完成率；支持部门内用户筛选。</li>
          </ul>
        </Card>

        {/* ════════ AI 能力 ════════ */}
        <Card id="collect-ai" title="AI 能力（尽力而为，降级优先）">
          <p className="mb-2">以下功能依赖 <code className="text-[var(--text-info)]">AI_API_KEY / AI_BASE_URL / AI_MODEL</code>（.env 配置，复用平台统一 AI 通道）；未配置时相关入口自动隐藏或返回 501——不打断表单收集主流程。</p>
          <div className="space-y-2">
            <div><b className="text-[var(--text)]">① 生成表单</b>：自然语言描述 → 表单 definition。路径：空画布点「AI 生成」或 <code>POST /api/forms/ai/generate</code>；非法定义自动重试 1 次，仍不通过则 422 列出逐条错误。</div>
            <div><b className="text-[var(--text)]">② 回复分析</b>：对 text/textarea 答案做情感分布+关键词+分类+摘要。<code>POST /api/forms/:id/responses/ai-analysis</code>；仅文本字段参与，非文本/未知字段进 skipped_fields；无有效文本返回 200 空结果（analyzed_count=0，不调 LLM）。</div>
            <div><b className="text-[var(--text)]">③ 异常检测</b>：本地统计规则 + AI 复核双层。<code>POST /api/forms/:id/responses/anomalies</code> 返回 <code>[&#123; response_id, score, reasons &#125;]</code>；无 Key 时仅跑本地规则层（不打断、不降级返回）。</div>
            <div><b className="text-[var(--text)]">④ 总结报告</b>：<code>POST /api/forms/:id/responses/ai-report</code>，取近 N 天回复生成本地统计骨架 + LLM 叙事；LLM 失败重试 1 次仍失败 → 降级返回 <code>stats + narrative:null + degraded:true + degraded_reason</code>，本地统计照常可用。</div>
            <div><b className="text-[var(--text)]">⑤ 智能推荐字段</b>：按表单主题推荐字段组合，<code>POST /api/forms/ai/suggest-fields</code>；LLM 失败重试 1 次后友好降级 <code>degraded=true</code>（建议性功能，降级优于报错）。</div>
          </div>
          <Callout kind="warn" title="无 Key 时表现" id="collect-ai-fallback" sec="collect-ai">
            前端通过 <code>GET /api/ai/status</code> 探测 Key 状态：未配置时隐藏「AI 生成」「AI 分析」「总结报告」入口；异常检测仍可用（仅本地规则层）；推荐字段按钮隐藏。所有降级均返回 200（除显式 501 接口外），不干扰主流程。
          </Callout>
        </Card>

        {/* ════════ 模板与市场 ════════ */}
        <Card id="collect-templates" title="模板库（6 个预置 + 自定义）">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>预置模板</b>：客户满意度、员工培训反馈、活动报名、物资领用、质量巡检、供应商信息采集（is_system=1）。</li>
            <li><b>我的模板</b>：表单编辑器「保存为模板」或从任意表单创建自定义模板；支持 CRUD。</li>
            <li><b>从模板创建</b>：<code>POST /api/form-templates/:id/apply</code>，表单定义+设置一键克隆（需传 name/title，name 唯一性校验）。</li>
            <li><b>一键克隆表单</b>：表单列表行菜单「克隆」→ <code>POST /api/forms/:id/clone</code>，深拷贝 definition/settings/theme，新表单 status=draft、title 追加「（副本）」。</li>
          </ul>
        </Card>

        <Card id="collect-market" title="模板市场（发布/发现/安装）">
          路径：表单「模板」tab 右上角「🏪 模板市场」或独立页 <code>/templates-market</code>。
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>发布到市场</b>：我的模板行「发布到模板市场」→ <code>POST /api/form-templates/:id/publish</code>，仅 owner 本人（非系统模板）。</li>
            <li><b>发现</b>：市场列表按 latest/downloads 排序，关键词搜索 name/description；仅 is_public=1 可见。</li>
            <li><b>安装</b>：「安装」按钮 → <code>POST /api/form-templates/:id/install</code>，复制一份为本人自定义模板（重名加时间戳），downloads+1。</li>
            <li><b>下架</b>：已发布模板行「从市场下架」→ <code>POST /api/form-templates/:id/unpublish</code>。</li>
          </ul>
        </Card>

        {/* ════════ 回收站与数据管理 ════════ */}
        <Card id="collect-trash" title="表单回收站（软删除 + 30 天清理）">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>移入回收站</b>：表单列表行菜单「删除」→ <code>DELETE /api/forms/:id</code>，置 <code>deleted_at=now / purge_at=now+30d / status=closed</code>；回复/分享等子记录原地保留。</li>
            <li><b>查看回收站</b>：表单页「回收站」tab（<code>GET /api/forms/trash</code>），显示剩余天数；管理员可见全部。</li>
            <li><b>恢复</b>：「恢复」按钮 → <code>POST /api/forms/trash/:id/restore</code>，永远成功；name 与现存冲突时自动追加「(恢复)」后缀（仍冲突则 _2/_3 递增）。</li>
            <li><b>彻底删除</b>：「彻底删除」→ <code>DELETE /api/forms/trash/:id</code>（ORM 级联清除回复/分享/文件）。</li>
            <li><b>自动清理</b>：系统启动 + 每日调度对 <code>purge_at &lt;= now</code> 的表单执行彻底删除；也可 <code>POST /api/forms/trash/purge</code> 手动触发（仅管理员）。</li>
          </ul>
        </Card>

        <Card id="collect-response-manage" title="回复管理（软删除/恢复/编辑）">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li><b>软删除单条</b>：回复列表行删除按钮 → <code>DELETE /api/forms/:id/responses/:rid</code>，置 <code>deleted_at</code>（不影响统计计数）。</li>
            <li><b>批量软删除</b>：勾选后「批量删除」→ <code>POST /api/forms/:id/responses/batch-delete</code>，返回 deleted_count + failed_ids。</li>
            <li><b>编辑回复</b>：回复行「编辑」按钮修改 answers（校验同提交）。</li>
            <li><b>数据保留策略</b>：表单 <code>settings.retention_days</code>（&gt;0）到期后自动清理过期回复（每日任务）；也可 <code>POST /api/forms/retention/cleanup</code> 手动触发。</li>
            <li><b>归档</b>：<code>POST /api/forms/:id/archive</code> 将当前回复打包为 JSON 归档文件下载；可查看/删除归档文件。</li>
          </ul>
        </Card>

        <Card id="collect-export" title="导出（匿名模式自动脱敏）">
          <ul className="mt-1 list-disc space-y-1 pl-4">
            <li>路径：表单「回复」tab 右上角「导出」。</li>
            <li>格式：csv（UTF-8 BOM）、json、xlsx（openpyxl 单 sheet，表头加粗）；列名优先字段 label，fallback field_id。</li>
            <li>匿名模式（<code>settings.anonymous_mode=true</code>）自动移除 respondent_ip / respondent_ua / respondent_info 列。</li>
            <li>敏感字段（config.sensitive=true）非 admin 导出时遮蔽为 <code>[ENCRYPTED]</code>。</li>
            <li>开放 API 导出：<code>GET /api/open/form/:id/data?format=json|csv</code>，需表单级 API Key。</li>
          </ul>
        </Card>

        {/* ════════ API 速查表 ════════ */}
        <Card id="collect-api" title="API 速查表（表单收集模块核心端点）">
          <p className="mb-2 text-[var(--text-2)]">路径以 main.py include_router 实际注册为准；鉴权：管理端需 JWT 登录，公开端无需登录（表单级 API Key 单独标注）。</p>
          <table className="tbl">
            <thead>
              <tr>
                <th className="w-40">方法 / 路径</th>
                <th className="w-20">鉴权</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms</td><td>登录</td><td>创建表单（201；409 name 冲突；422 definition 无效）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms</td><td>登录</td><td>列表（分页/状态/关键词）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id</td><td>登录</td><td>详情（含回复统计摘要）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">PUT /api/forms/:id</td><td>登录</td><td>更新定义</td></tr>
              <tr className="text-[12px]"><td className="font-mono">DELETE /api/forms/:id</td><td>登录</td><td>软删除（移入回收站，30天后彻底删）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/publish</td><td>登录</td><td>发布（draft→published，生成 token）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/close</td><td>登录</td><td>关闭（published→closed）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/reopen</td><td>登录</td><td>重新打开（closed→published）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/share</td><td>登录</td><td>创建分享链接（201）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/shares</td><td>登录</td><td>分享链接列表</td></tr>
              <tr className="text-[12px]"><td className="font-mono">DELETE /api/forms/:id/shares/:sid</td><td>登录</td><td>撤销分享（204）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/responses</td><td>登录</td><td>回复列表（分页/筛选）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/responses/stats</td><td>登录</td><td>每字段分布/总数/趋势</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/responses/export</td><td>登录</td><td>导出（csv/json/xlsx）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">PUT /api/forms/:id/responses/:rid</td><td>登录</td><td>编辑单条回复</td></tr>
              <tr className="text-[12px]"><td className="font-mono">DELETE /api/forms/:id/responses/:rid</td><td>登录</td><td>软删除单条回复</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/responses/batch-delete</td><td>登录</td><td>批量软删除</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/usage</td><td>登录</td><td>使用统计（总量/完成率/平均耗时/14天趋势/by_status）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/clone</td><td>登录</td><td>克隆表单（深拷贝→草稿，201）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/qrcode</td><td>登录</td><td>QR 码图片（png/svg；small/medium/large）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/analytics/trends</td><td>登录</td><td>多维度分析趋势图</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/analytics/fields</td><td>登录</td><td>字段级交叉分析</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/upload-signature</td><td>登录</td><td>文件上传预签名</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/openapi.json</td><td>登录</td><td>该表单 OpenAPI 文档</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/apikeys</td><td>登录</td><td>创建表单级 API Key（201，明文仅返回一次）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/apikeys</td><td>登录</td><td>列出表单 API Key</td></tr>
              <tr className="text-[12px]"><td className="font-mono">DELETE /api/forms/:id/apikeys/:kid</td><td>登录</td><td>删除表单 API Key（204）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/open/form/:id/data</td><td>表单API Key</td><td>开放数据查询（json/csv）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/webhooks</td><td>登录</td><td>创建 Webhook 配置</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/webhooks</td><td>登录</td><td>列出 Webhook</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/webhooks/:wid/test</td><td>登录</td><td>测试 Webhook</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/push-configs</td><td>登录</td><td>创建企微/飞书推送</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/push-configs</td><td>登录</td><td>列出推送配置</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/ai/generate</td><td>登录</td><td>AI 生成表单（501 if no Key）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/ai/suggest-fields</td><td>登录</td><td>AI 推荐字段（降级返回 degraded）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/responses/ai-analysis</td><td>登录</td><td>AI 情感/关键词/摘要（501 if no Key）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/responses/ai-report</td><td>登录</td><td>AI 总结报告（降级返回 degraded）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/responses/anomalies</td><td>登录</td><td>异常回复检测（本地规则必可用）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/archive</td><td>登录</td><td>打包归档回复（JSON 下载）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/:id/archives</td><td>登录</td><td>归档文件列表</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/:id/approval-chains</td><td>登录</td><td>创建审批链</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/approvals/pending</td><td>登录</td><td>我的待审批列表</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/approvals/:id/approve</td><td>登录</td><td>审批通过</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/approvals/:id/reject</td><td>登录</td><td>审批驳回</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/form-templates</td><td>登录</td><td>模板列表（含预置+我的）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/form-templates</td><td>登录</td><td>创建自定义模板</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/form-templates/:id/apply</td><td>登录</td><td>从模板新建表单</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/form-templates/:id/publish</td><td>登录</td><td>发布到模板市场</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/form-templates/:id/unpublish</td><td>登录</td><td>从市场下架</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/form-templates/marketplace</td><td>登录</td><td>市场列表（is_public=1）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/form-templates/:id/detail</td><td>登录</td><td>市场模板详情</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/form-templates/:id/install</td><td>登录</td><td>安装模板为本人副本（201）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/forms/trash</td><td>登录</td><td>回收站列表</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/trash/:id/restore</td><td>登录</td><td>恢复表单（永远成功，重名加(恢复)后缀）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">DELETE /api/forms/trash/:id</td><td>登录</td><td>彻底删除（204）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/trash/purge</td><td>管理员</td><td>手动清理已到期表单</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/forms/retention/cleanup</td><td>登录</td><td>手动触发回复过期清理</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/departments/sync</td><td>登录</td><td>SSO 部门树同步</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/departments/:id/stats</td><td>登录</td><td>部门统计</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/sso/configs</td><td>登录</td><td>SSO 配置列表</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /api/sso/configs</td><td>登录</td><td>创建 OIDC 配置</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /api/sso/login/:id</td><td>—</td><td>OIDC 登录入口（重定向到 IdP）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token</td><td>—</td><td>公开填写页（无需登录）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /form/:token/responses</td><td>—</td><td>提交回复（201；400 校验；410 关闭；429 限频）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/status</td><td>—</td><td>表单状态检查</td></tr>
              <tr className="text-[12px]"><td className="font-mono">POST /form/:token/upload</td><td>—</td><td>文件上传（返回 file_id）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/embed</td><td>—</td><td>iframe 嵌入精简页</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/sdk.js</td><td>—</td><td>JS SDK 脚本（弹窗/内嵌挂载）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/manifest.webmanifest</td><td>—</td><td>PWA manifest</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/sw.js</td><td>—</td><td>Service Worker（离线缓存）</td></tr>
              <tr className="text-[12px]"><td className="font-mono">GET /form/:token/captcha</td><td>—</td><td>获取图形验证码</td></tr>
            </tbody>
          </table>
          <p className="mt-2 text-xs text-[var(--text-3)]">完整路径与响应 schema 以 <code>backend/app/main.py</code> include_router 注册为准；字段级 schema 参见各 router 的 Pydantic model。</p>
        </Card>

        {/* ════════ FAQ ════════ */}
        <Card id="collect-faq" title="FAQ（表单收集）">
          <div className="space-y-3">
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">忘记管理员密码怎么办？</b></div>
              </div>
              <div className="ml-4 mt-0.5">单管理员部署无自助找回：需另一管理员在「用户管理」→「重置密码」设置新密码并传达（重置后该用户强制改密）；如为唯一管理员，只能手动更新数据库 password_hash（或通过初始化脚本调用重置接口）。默认密码 <code>admin123</code> 仅新建部署有效，首次登录强制改密。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">换了浏览器/设备，登录状态还在吗？</b></div>
              </div>
              <div className="ml-4 mt-0.5">不在。JWT 按签发时定格过期（默认 24h，管理员可在设置页「登录会话时长」调整）；每个设备独立签发，登出仅失效当前设备（删 user_sessions 行）。管理员可强制下线全部会话（token_version+1）。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">回复删除了能找回吗？</b></div>
              </div>
              <div className="ml-4 mt-0.5">当前 <b>不支持</b> 恢复。单条/批量软删除后 <code>deleted_at</code> 置位，从列表/统计中移除，数据仍在库中但无前端恢复入口；仅管理员可直接操作数据库还原。正式删除路径：软删 → 进入回收站 → 彻底删除（30 天自动或手动 purge），此后不可恢复。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">回收站 30 天到期会通知我吗？</b></div>
              </div>
              <div className="ml-4 mt-0.5">回收站列表项显示「剩余 N 天」，但系统不会在到期前主动推送提醒。建议在到期前恢复或手动「彻底删除」；到期自动清理在服务启动和每日任务中执行，清理后不可恢复。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">匿名模式到底收集了什么？</b></div>
              </div>
              <div className="ml-4 mt-0.5"><code>anonymous_mode=true</code> 时：不收集 IP / User-Agent / respondent_info；导出时这三列自动移除。表单字段答案本身仍按原规则收集（含文件上传）。匿名 ≠ 不存储数据——数据仍在库中，仅脱敏来源信息。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">频率限制触发条件是什么？</b></div>
              </div>
              <div className="ml-4 mt-0.5">按 <code>settings.rate_limit_per_ip</code>（每小时每 IP 上限）；同一 IP 同一表单提交超限返回 <code>429 + Retry-After</code> 头（提示「提交过于频繁」）。当前仅 IP 级，无用户级限频（登录态场景可用 <code>one_response_per_user</code> 替代）。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">没配置 AI Key，哪些功能受影响？</b></div>
              </div>
              <div className="ml-4 mt-0.5">「AI 生成表单」「AI 分析」「总结报告」「智能推荐字段」入口隐藏或 501；<b>异常检测仍可用</b>（仅本地统计规则层，不依赖 LLM）；表单收集/统计/导出/企业集成等主流程完全不受影响。前端通过 <code>GET /api/ai/status</code> 探测 Key 状态。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">模板市场谁能看到/安装？</b></div>
              </div>
              <div className="ml-4 mt-0.5">仅 <code>is_public=1</code> 的模板出现在市场列表；发布权限仅 owner 本人（系统模板不可发布）。安装后副本归当前用户所有（重名加时间戳），与原模板解耦——原模板下架/删除不影响已安装副本。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">嵌入页白屏怎么排查？</b></div>
              </div>
              <div className="ml-4 mt-0.5">常见原因：① 表单未发布（token 存在但 status≠published，公开端返回 410）；② 分享链接已过期（<code>expires_at</code>）或已撤销（is_active=0）；③ 父页面 CSP 限制 iframe 加载（需允许 <code>frame-src</code> 包含域名）；④ SDK 引用 <code>sdk.js</code> 的域名与当前站不同源（跨域需 HTTPS + 对应 CORS）。排查顺序：浏览器控制台 Network → 看 <code>/form/:token</code> 实际返回码与 body。</div>
            </div>
            <div>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 text-[var(--text-info)]">Q:</span>
                <div><b className="text-[var(--text)]">Webhook 签名失败怎么排查？</b></div>
              </div>
              <div className="ml-4 mt-0.5">请求头 <code>X-Webhook-Signature: sha256=...</code>，值 = HMAC-SHA256(secret, body_raw_bytes)。常见原因：① 消费方解析 body 后重新序列化（空格/key 顺序变化导致 hash 不一致）——应取原始字节签名；② secret 配置不一致（表单「推送」tab 查看 secret 前缀是否匹配）；③ 未 URL-decode 签名值（直接比对十六进制字符串）；④ 重试时 body 未幂等（同一事件可能重试，签名应一致）。消费方验签示例：<code>hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()</code>。</div>
            </div>
          </div>
        </Card>

      </div>
    </div>
  )
}
