/**
 * orgspace X1：组织资源总览页（00 文档 §8-2 特色——竞品要翻多个菜单才能看全组织资源，
 * 我们一页搞定）。布局（用户偏好 airy card grids 白底圆角单层卡）：
 *   ① 统计卡网格：流程/数据源/表单/成员 四张可点击大数字卡（点卡片直达对应域页面）；
 *   ② 按类型分布条：最近改动流内 entity_type 占比的堆叠横条 + 图例；
 *   ③ 最近改动流：复用 GET /api/orgs/{id}/changes 前 20 条（人话摘要时间线精简版）；
 *   ④ 快捷入口：五枚直达 chip。
 *
 * 数据口径（诚实标注）：X-Org-Id 由 client.ts 全局注入且不可按请求覆盖——本页统计
 * 与列表页完全同源（组织资源集 ∪ 我的个人资源集，P2-D 后端裁决），不重复造后端端点。
 * 展示组织解析：localStorage 当前组织 > 我参与的第一个组织（仅显示口径，不代写切换器状态）。
 * API 全部走既有封装（api/orgs.ts + client.ts 各域 Api），本文件零新增端点。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  dataSourceApi,
  flowApi,
  formsApi,
  getCurrentOrgId,
} from '../api/client'
import { orgsApi } from '../api/orgs'
import type { ChangeLogItem, Org, OrgMemberItem } from '../api/orgs'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { LoadError } from '../components/Skeleton'
import { useMediaQuery } from '../lib/mobile'
import { fmtRelative } from '../lib/time'

/* ---------------- 类型分布配色/文案（与 OrgChangesPage 徽标同族语义） ---------------- */

const DIST_META: Record<string, { label: string; color: string }> = {
  flow: { label: '流程', color: '#3b82f6' },
  datasource: { label: '数据源', color: '#22c55e' },
  form: { label: '表单', color: '#8b5cf6' },
  api_key: { label: 'API Key', color: '#f97316' },
  schedule: { label: '定时任务', color: '#f59e0b' },
  testcase: { label: '测试用例', color: '#38bdf8' },
  org: { label: '组织', color: '#ef4444' },
  member: { label: '成员', color: '#10b981' },
}

/** 头像底色：按 actor_id 稳定散列（与 OrgChangesPage 同族柔和色） */
const AVATAR_COLORS = [
  'bg-blue-500/15 text-blue-400',
  'bg-green-500/15 text-green-400',
  'bg-violet-500/15 text-violet-400',
  'bg-amber-500/15 text-amber-400',
  'bg-red-500/15 text-red-400',
]

function avatarColor(id: number): string {
  return AVATAR_COLORS[Math.abs(id) % AVATAR_COLORS.length]
}

function actorName(c: ChangeLogItem): string {
  return c.actor_nickname || c.actor_username || (c.actor_id ? `用户#${c.actor_id}` : '系统')
}

function avatarChar(name: string): string {
  const ch = name.trim().charAt(0).toUpperCase()
  return ch || '?'
}

/* ---------------- 本地小图标（App.tsx 图标不导出，同族 stroke 风格自绘） ---------------- */

type IconProps = { className?: string }

function IconSvg({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      {children}
    </svg>
  )
}

const IconFlowMini = ({ className }: IconProps) => (
  <IconSvg className={className}>
    <circle cx="6" cy="6" r="2.5" />
    <circle cx="18" cy="18" r="2.5" />
    <path d="M6 8.5V15a3 3 0 0 0 3 3h6.5" />
  </IconSvg>
)

const IconDbMini = ({ className }: IconProps) => (
  <IconSvg className={className}>
    <ellipse cx="12" cy="5.5" rx="7" ry="2.8" />
    <path d="M5 5.5v13c0 1.55 3.13 2.8 7 2.8s7-1.25 7-2.8v-13" />
    <path d="M19 12c0 1.55-3.13 2.8-7 2.8S5 13.55 5 12" />
  </IconSvg>
)

const IconFormMini = ({ className }: IconProps) => (
  <IconSvg className={className}>
    <rect x="5" y="3.5" width="14" height="17" rx="2" />
    <path d="M9 8h6M9 12h6M9 16h3.5" />
  </IconSvg>
)

const IconUsersMini = ({ className }: IconProps) => (
  <IconSvg className={className}>
    <circle cx="9" cy="8" r="3.2" />
    <path d="M3.5 20c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5" />
    <path d="M16 5.6a3.2 3.2 0 0 1 0 4.9M17.8 15.4c1.5.8 2.5 2.4 2.9 4.6" />
  </IconSvg>
)

/** 统计卡：白底圆角单层卡，名称左上 + 大数字 + 右上渐变图标块；整卡 <Link> 直达目标页 */
function StatTile({
  label,
  value,
  sub,
  to,
  gradient,
  icon,
  testId,
}: {
  label: string
  value: number | null
  sub: string
  to: string
  gradient: string
  icon: React.ReactNode
  testId: string
}) {
  return (
    <Link
      to={to}
      data-testid={testId}
      className="card card-hover flex items-start justify-between gap-2 rounded-[14px] p-4"
      aria-label={`${label} ${value ?? '—'}，点击打开${label}页面`}
    >
      <div className="min-w-0">
        <div className="text-[11px] text-[var(--text-3)]">{label}</div>
        <div className="tnum mt-1 text-[26px] font-bold leading-none tracking-tight text-[var(--text)]">
          {value === null ? <span className="inline-block h-[26px] w-10 animate-pulse rounded bg-[var(--bg-inset)] align-middle" /> : value}
        </div>
        <div className="mt-1.5 truncate text-[11px] text-[var(--text-3)]">{sub}</div>
      </div>
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-gradient-to-br text-white ${gradient}`}>
        {icon}
      </span>
    </Link>
  )
}

export default function OrgOverviewPage() {
  const navigate = useNavigate()
  const isMobile = useMediaQuery('(max-width: 767px)')
  const [orgs, setOrgs] = useState<Org[] | null>(null)
  /** 展示用的组织（当前上下文 > 第一个组织）；null=尚未解析 */
  const [org, setOrg] = useState<Org | null>(null)
  const [members, setMembers] = useState<OrgMemberItem[] | null>(null)
  const [changes, setChanges] = useState<ChangeLogItem[] | null>(null)
  /* 各域计数：null=加载中 */
  const [flowCount, setFlowCount] = useState<number | null>(null)
  const [dsCount, setDsCount] = useState<number | null>(null)
  const [formCount, setFormCount] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)

  /** 解析展示组织：localStorage 当前组织优先（须仍在我的组织列表里），否则第一个 */
  const resolveOrg = (list: Org[]): Org | null => {
    if (list.length === 0) return null
    const cur = getCurrentOrgId()
    return list.find((o) => o.id === cur) ?? list[0]
  }

  const loadOrgs = useCallback(async () => {
    setError('')
    try {
      const out = await orgsApi.list()
      setOrgs(out.orgs)
      setOrg(resolveOrg(out.orgs))
    } catch (err: any) {
      setError(err?.message || '加载组织失败')
    }
    // tick 变化触发整体重载
  }, [tick])

  useEffect(() => {
    void loadOrgs()
  }, [loadOrgs])

  /** 组织确定后并行拉取：三域列表计数（X-Org-Id 自动注入，口径=列表页所见）+ 成员 + 最近 20 条改动 */
  useEffect(() => {
    if (!org) return
    let cancelled = false
    setFlowCount(null)
    setDsCount(null)
    setFormCount(null)
    setMembers(null)
    setChanges(null)
    void (async () => {
      const [flows, datasources, forms, mems] = await Promise.allSettled([
        flowApi.list(),
        dataSourceApi.list(),
        formsApi.list({ page_size: 100 }),
        orgsApi.listMembers(org.id),
      ])
      if (cancelled) return
      if (flows.status === 'fulfilled') setFlowCount(flows.value.length)
      else setError(flows.reason?.message || '加载流程失败')
      if (datasources.status === 'fulfilled') setDsCount(datasources.value.length)
      if (forms.status === 'fulfilled') setFormCount(forms.value.total)
      try {
        const out = await orgsApi.listChanges(org.id, { limit: 20 })
        if (!cancelled) setChanges(out.items)
      } catch (err: any) {
        if (!cancelled) setError(err?.message || '加载改动记录失败')
      }
      if (mems.status === 'fulfilled') setMembers(mems.value)
      else if (!cancelled && !error) setError(mems.reason?.message || '加载成员失败')
    })()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [org?.id, tick])

  /** 分布条数据：最近改动流内按 entity_type 聚合（降序，最多 6 类，其余并入图例省略） */
  const distribution = useMemo(() => {
    const counts = new Map<string, number>()
    for (const c of changes ?? []) counts.set(c.entity_type, (counts.get(c.entity_type) ?? 0) + 1)
    const total = [...counts.values()].reduce((a, b) => a + b, 0)
    const rows = [...counts.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 6)
      .map(([type, n]) => ({
        type,
        n,
        pct: total > 0 ? Math.round((n / total) * 100) : 0,
        ...(DIST_META[type] ?? { label: type, color: '#94a3b8' }),
      }))
    return { rows, total }
  }, [changes])

  const loadingStats = flowCount === null || dsCount === null || formCount === null || members === null
  const contextHint =
    org && getCurrentOrgId() !== org.id
      ? '当前为个人空间或原组织已不可见，以下展示你参与的组织概况'
      : ''

  /* 无任何组织：空态引导（与 OrgChangesPage 同族文案） */
  if (orgs !== null && orgs.length === 0) {
    return (
      <div className="mx-auto max-w-6xl p-6 max-md:p-3">
        {!isMobile && (
          <div className="page-head mb-4">
            <div>
              <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">组织资源总览</h1>
              <p className="mt-1 text-[12px] text-[var(--text-3)]">一个页面看全组织的流程、数据源、表单与最近动向</p>
            </div>
          </div>
        )}
        <div className="card p-10 text-center" data-testid="org-overview-no-org">
          <div className="text-sm text-[var(--text-2)]">你还没有加入任何组织</div>
          <div className="mt-1.5 text-xs text-[var(--text-3)]">创建组织并邀请同事，或通过邀请链接加入后即可在这里看全组织资源</div>
          <button type="button" className="btn btn-primary mx-auto mt-4 px-4 py-1.5 text-xs" onClick={() => navigate('/orgs')} data-testid="org-overview-goto-orgs">
            前往我的组织
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3">
      {/* 页头 */}
      {isMobile ? (
        <MobilePageHeader title="组织资源总览" subtitle="一页看全组织资源与最近动向" />
      ) : (
        <div className="page-head mb-4">
          <div>
            <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]" data-testid="org-overview-header">
              组织资源总览
              {org && (
                <span className="ml-2.5 inline-flex translate-y-[-2px] items-center gap-1 rounded-full bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--text-info)]">
                  {org.name}
                </span>
              )}
            </h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
              一个页面看全组织的流程、数据源、表单与最近动向{contextHint ? `——${contextHint}` : ''}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {org && (
              <Link to={`/orgs/${org.id}`} className="btn px-3 text-[12px]" data-testid="org-overview-manage">
                管理组织
              </Link>
            )}
            <button
              type="button"
              className="btn px-3 text-[12px]"
              onClick={() => setTick((t) => t + 1)}
              disabled={loadingStats}
              data-testid="org-overview-refresh"
            >
              刷新
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="mb-4" data-testid="org-overview-error">
          <LoadError message={error.includes('404') ? '组织不存在或你还不是成员' : error} onRetry={() => setTick((t) => t + 1)} />
        </div>
      )}

      {/* ① 统计卡网格（整卡即入口） */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="org-overview-stats">
        <StatTile
          testId="stat-flow"
          label="流程"
          value={flowCount}
          sub={flowCount === null ? '加载中' : '点击进入流程管理'}
          to="/flows"
          gradient="from-[#3b82f6] to-[#6366f1]"
          icon={<IconFlowMini className="h-[18px] w-[18px]" />}
        />
        <StatTile
          testId="stat-datasource"
          label="数据源"
          value={dsCount}
          sub={dsCount === null ? '加载中' : '点击进入数据源'}
          to="/datasources"
          gradient="from-[#22c55e] to-[#14b8a6]"
          icon={<IconDbMini className="h-[18px] w-[18px]" />}
        />
        <StatTile
          testId="stat-form"
          label="表单"
          value={formCount}
          sub={formCount === null ? '加载中' : '点击进入收集表单'}
          to="/forms"
          gradient="from-[#8b5cf6] to-[#d946ef]"
          icon={<IconFormMini className="h-[18px] w-[18px]" />}
        />
        <StatTile
          testId="stat-member"
          label="成员数"
          value={members === null ? null : members.length}
          sub={members === null ? '加载中' : '点击进入成员与邀请'}
          to={org ? `/orgs/${org.id}` : '/orgs'}
          gradient="from-[#f59e0b] to-[#f97316]"
          icon={<IconUsersMini className="h-[18px] w-[18px]" />}
        />
      </div>

      {/* ② 分布条 + ④ 快捷入口（桌面双栏，移动堆叠） */}
      <div className="mt-4 grid gap-3 md:grid-cols-[1fr_260px]">
        <div className="card rounded-[14px] p-4" data-testid="org-overview-dist">
          <div className="flex items-baseline justify-between gap-2">
            <div className="text-[13px] font-semibold text-[var(--text)]">最近改动类型分布</div>
            <div className="text-[11px] text-[var(--text-3)]">{distribution.total} 条记录样本</div>
          </div>
          {changes === null ? (
            <div className="mt-3 h-3 animate-pulse rounded-full bg-[var(--bg-inset)]" data-testid="org-overview-dist-loading" />
          ) : distribution.rows.length === 0 ? (
            <div className="mt-3 text-xs text-[var(--text-3)]">还没有改动记录——创建或修改资源后会自动出现在这里</div>
          ) : (
            <>
              <div className="mt-3 flex h-3 overflow-hidden rounded-full bg-[var(--bg-inset)]" role="img" aria-label="最近改动类型分布条">
                {distribution.rows.map((r) => (
                  <span
                    key={r.type}
                    data-testid={`dist-seg-${r.type}`}
                    title={`${r.label} ${r.n} 条（${r.pct}%）`}
                    style={{ width: `${Math.max(r.pct, 3)}%`, background: r.color }}
                    className="h-full transition-[width] duration-300"
                  />
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5">
                {distribution.rows.map((r) => (
                  <span key={r.type} className="inline-flex items-center gap-1.5 text-[11px] text-[var(--text-2)]">
                    <span aria-hidden className="inline-block h-2 w-2 rounded-full" style={{ background: r.color }} />
                    {r.label}
                    <span className="tnum text-[var(--text-3)]">{r.n}</span>
                  </span>
                ))}
              </div>
            </>
          )}
          {/* 统计口径诚实标注 */}
          <p className="mt-3 border-t border-[var(--border)] pt-2 text-[11px] leading-relaxed text-[var(--text-3)]">
            口径说明：以上统计与各列表页所见一致——组织共享资源 ∪ 你的个人资源（随顶栏组织上下文切换）；分布条取样自最近 {changes?.length ?? 0} 条改动。
          </p>
        </div>

        {/* 快捷入口 */}
        <div className="card flex flex-col rounded-[14px] p-4" data-testid="org-overview-shortcuts">
          <div className="text-[13px] font-semibold text-[var(--text)]">快捷入口</div>
          <nav className="mt-2 grid gap-1">
            {[
              { to: '/flows', label: '流程管理', desc: '查看与编辑全部流程' },
              { to: '/datasources', label: '数据源', desc: '连接与测试数据连接' },
              { to: '/forms', label: '收集表单', desc: '表单与响应数据' },
              { to: '/monitor', label: '运行监控', desc: '流程运行状态一览' },
              { to: '/org-changes', label: '改动记录', desc: '完整时间线与筛选' },
            ].map((it) => (
              <Link
                key={it.to}
                to={it.to}
                className="flex items-center justify-between rounded-[10px] px-2.5 py-2 text-[12px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                data-testid={`shortcut-${it.to.replace(/^\/+/, '').replace(/[/:]/g, '-')}`}
              >
                <span>
                  {it.label}
                  <span className="ml-2 text-[10px] text-[var(--text-3)]">{it.desc}</span>
                </span>
                <span aria-hidden className="text-[var(--text-3)]">→</span>
              </Link>
            ))}
          </nav>
        </div>
      </div>

      {/* ③ 最近改动流（前 20 条精简时间线） */}
      <div className="card mt-4 rounded-[14px] p-4" data-testid="org-overview-recent">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[13px] font-semibold text-[var(--text)]">最近改动</div>
          <Link to="/org-changes" className="text-[11px] text-(--accent) hover:underline" data-testid="org-overview-all-changes">
            查看全部 →
          </Link>
        </div>
        {changes === null ? (
          <ol className="mt-3 grid gap-2" data-testid="org-overview-loading">
            {[0, 1, 2].map((i) => (
              <li key={i} className="flex animate-pulse items-center gap-3 rounded-xl border border-[var(--border)] p-3">
                <div className="h-8 w-8 shrink-0 rounded-full bg-[var(--bg-inset)]" />
                <div className="grid flex-1 gap-1.5">
                  <div className="h-3 w-3/5 rounded bg-[var(--bg-inset)]" />
                  <div className="h-2.5 w-2/5 rounded bg-[var(--bg-inset)]" />
                </div>
              </li>
            ))}
          </ol>
        ) : changes.length === 0 ? (
          <div className="py-8 text-center text-xs text-[var(--text-3)]" data-testid="org-overview-recent-empty">
            还没有改动记录——组织内的创建 / 更新都会以人话摘要出现在这里
          </div>
        ) : (
          <ol className="mt-2 grid" data-testid="org-overview-timeline">
            {changes.slice(0, 20).map((c) => (
              <li key={c.id} className="flex items-center gap-3 border-b border-[var(--border)] py-2.5 last:border-b-0" data-testid={`org-overview-row-${c.id}`}>
                <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[12px] font-medium ${avatarColor(c.actor_id ?? 0)}`}>
                  {avatarChar(actorName(c))}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[12px] leading-relaxed text-[var(--text-2)]">{c.summary || `${actorName(c)} 更新了 ${(DIST_META[c.entity_type] ?? { label: c.entity_type }).label}`}</div>
                </div>
                <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--text-3)]">{fmtRelative(c.created_at)}</span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}
