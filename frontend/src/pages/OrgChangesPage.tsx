/**
 * orgspace P3-I：改动记录时间线（GET /api/orgs/{id}/changes）。
 *
 * 人话摘要时间线：操作者头像（昵称首字，颜色按用户哈希稳定取色）+ summary 主文案
 * + entity_type 徽标（与后端 _ENTITY_TYPES 冻结字面量对齐）+ 相对时间（lib/time
 * naive-UTC 口径）。筛选条：entity_type 下拉 + actor 下拉（从数据内聚合去重）。
 *
 * API 自建轻量 fetch 封装（本卡红线：不依赖 P3-F 的 client.ts/orgs.ts——INTEG-P3
 * 合并时如出现重复封装由收口卡统一到 orgs.ts；此处 token 取 localStorage 同键名）。
 * 组织选择：?org=<id> URL 参数优先 > localStorage 记忆 > 我参与的第一个组织；
 * 无任何组织时给空态引导。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { fmtRelative } from '../lib/time'
import { toast } from '../lib/toast'

// ---------- 轻量 fetch 封装（自建，不依赖 ../api/client.ts） ----------

const TOKEN_KEY = 'datasail_token' // 与 client.ts 同键（登录态单源）

class ChangesApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { ...(init?.headers as Record<string, string>) }
  if (!(init?.body instanceof FormData)) headers['Content-Type'] = 'application/json'
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) headers['Authorization'] = `Bearer ${token}`
  let res: Response
  try {
    res = await fetch(path, { ...init, headers })
  } catch {
    throw new ChangesApiError(0, '网络连接失败')
  }
  if (res.status === 401) {
    // 登录态失效：与全局兜底同语义回登录页（hash router）
    if (!window.location.hash.startsWith('#/login')) window.location.hash = '#/login'
    throw new ChangesApiError(401, '登录态已失效')
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      detail = data.detail || detail
    } catch {
      /* ignore */
    }
    throw new ChangesApiError(res.status, res.status === 404 ? '组织不存在或你还不是成员' : detail || `请求失败(${res.status})`)
  }
  if (res.status === 204) return undefined as T
  try {
    return (await res.json()) as T
  } catch {
    throw new ChangesApiError(0, '网络连接失败')
  }
}

// ---------- 类型（对照 INTEG-P2 分支 orgs.py changes 端点响应逐字段） ----------

interface OrgSummary {
  id: number
  name: string
  slug: string
  description: string
  my_role: string | null
}

interface ChangeItem {
  id: number
  actor_id: number | null
  actor_username: string | null
  actor_nickname: string | null
  entity_type: string
  entity_id: number
  action: string
  summary: string
  diff: Record<string, unknown> | null
  created_at: string | null
}

/** entity_type 徽标配色（badge 类见 index.css；冻结字面量：flow/datasource/form/api_key/schedule/testcase/org/member） */
const ENTITY_BADGE: Record<string, string> = {
  flow: 'badge badge-blue',
  datasource: 'badge badge-green',
  form: 'badge badge-violet',
  api_key: 'badge badge-orange',
  schedule: 'badge badge-amber',
  testcase: 'badge badge-blue',
  org: 'badge badge-red',
  member: 'badge badge-green',
}

const ENTITY_LABEL: Record<string, string> = {
  flow: '流程',
  datasource: '数据源',
  form: '表单',
  api_key: 'API Key',
  schedule: '定时任务',
  testcase: '测试用例',
  org: '组织',
  member: '成员',
}

const ACTION_LABEL: Record<string, string> = {
  create: '创建',
  update: '更新',
  delete: '删除',
  run: '运行',
  share: '分享',
  permission_change: '权限变更',
}

/** 头像底色：按 actor_id 稳定散列到一组柔和色（同人恒同色，一眼区分操作者） */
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

function actorName(c: ChangeItem): string {
  return c.actor_nickname || c.actor_username || (c.actor_id ? `用户#${c.actor_id}` : '系统')
}

function avatarChar(name: string): string {
  const ch = name.trim().charAt(0).toUpperCase()
  return ch || '?'
}

export default function OrgChangesPage() {
  /** ?org= 参数 > localStorage 记忆 > 首个组织 */
  const [orgId, setOrgId] = useState<number>(() => {
    const q = Number(new URLSearchParams(window.location.hash.split('?')[1] || '').get('org'))
    if (Number.isInteger(q) && q > 0) return q
    const memo = Number(localStorage.getItem('datasail_changes_org') || 0)
    if (Number.isInteger(memo) && memo > 0) return memo
    return 0
  })
  const [orgs, setOrgs] = useState<OrgSummary[] | null>(null)
  const [items, setItems] = useState<ChangeItem[] | null>(null)
  const [error, setError] = useState('')
  /* 筛选：entity_type 固定集合下拉；actor 从当前数据聚合 */
  const [fEntity, setFEntity] = useState('')
  const [fActor, setFActor] = useState('')

  const loadOrgs = useCallback(async () => {
    try {
      const out = await req<{ orgs: OrgSummary[] }>('/api/orgs')
      setOrgs(out.orgs)
      if (out.orgs.length === 0) return
      setOrgId((cur) => (cur > 0 && out.orgs.some((o) => o.id === cur) ? cur : out.orgs[0].id))
    } catch (err: any) {
      setError(err.message || '加载组织失败')
    }
  }, [])

  useEffect(() => {
    loadOrgs()
  }, [loadOrgs])

  useEffect(() => {
    if (!orgId) return
    let cancelled = false
    setItems(null)
    setError('')
    req<{ items: ChangeItem[] }>(`/api/orgs/${orgId}/changes?limit=100`)
      .then((out) => {
        if (!cancelled) {
          setItems(out.items)
          localStorage.setItem('datasail_changes_org', String(orgId))
        }
      })
      .catch((err: any) => {
        if (!cancelled) setError(err.message || '加载改动记录失败')
      })
    return () => {
      cancelled = true
    }
  }, [orgId])

  /** 操作者下拉选项：当前数据内按 actor 聚合去重 */
  const actorOptions = useMemo(() => {
    const map = new Map<number, string>()
    for (const it of items ?? []) {
      if (it.actor_id && !map.has(it.actor_id)) map.set(it.actor_id, actorName(it))
    }
    return [...map.entries()].map(([id, name]) => ({ id, name }))
  }, [items])

  const filtered = useMemo(
    () =>
      (items ?? []).filter(
        (c) =>
          (!fEntity || c.entity_type === fEntity) &&
          (!fActor || String(c.actor_id ?? '') === fActor),
      ),
    [items, fEntity, fActor],
  )

  const hasAnyFilter = Boolean(fEntity || fActor)

  return (
    <div className="mx-auto w-full max-w-[880px] p-4 md:p-6">
      {/* 页头 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3" data-testid="org-changes-header">
        <div>
          <h1 className="text-base font-semibold text-[var(--text)]">改动记录</h1>
          <p className="mt-0.5 text-xs text-[var(--text-3)]">组织内的全部业务改动留痕——谁在何时改了什么</p>
        </div>
        {/* 组织切换：我参与的组织列表（无 P3-F 切换器时的独立入口） */}
        <select
          className="rounded-lg border border-[var(--border)] bg-[var(--bg-inset)] px-2.5 py-1.5 text-xs text-[var(--text)] outline-none focus:border-(--accent)"
          value={orgId || ''}
          onChange={(e) => setOrgId(Number(e.target.value))}
          data-testid="org-changes-org-select"
        >
          {(orgs ?? []).map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </select>
      </div>

      {/* 筛选条：entity_type + 操作者 */}
      <div className="mb-4 flex flex-wrap items-center gap-2" data-testid="org-changes-filters">
        <select
          className="rounded-lg border border-[var(--border)] bg-[var(--bg-inset)] px-2 py-1.5 text-xs text-[var(--text)] outline-none focus:border-(--accent)"
          value={fEntity}
          onChange={(e) => setFEntity(e.target.value)}
          data-testid="org-changes-filter-entity"
        >
          <option value="">全部类型</option>
          {Object.entries(ENTITY_LABEL).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <select
          className="rounded-lg border border-[var(--border)] bg-[var(--bg-inset)] px-2 py-1.5 text-xs text-[var(--text)] outline-none focus:border-(--accent)"
          value={fActor}
          onChange={(e) => setFActor(e.target.value)}
          data-testid="org-changes-filter-actor"
        >
          <option value="">全部成员</option>
          {actorOptions.map((a) => (
            <option key={a.id} value={String(a.id)}>
              {a.name}
            </option>
          ))}
        </select>
        {hasAnyFilter && (
          <button
            type="button"
            className="text-xs text-(--accent) hover:underline"
            onClick={() => {
              setFEntity('')
              setFActor('')
            }}
            data-testid="org-changes-filter-clear"
          >
            清除筛选
          </button>
        )}
        <span className="ml-auto text-[11px] text-[var(--text-3)]">{filtered.length} 条记录</span>
      </div>

      {/* 主体三态 */}
      {items === null && !error ? (
        <div className="grid gap-2" data-testid="org-changes-loading">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex animate-pulse items-center gap-3 rounded-xl border border-[var(--border)] p-4">
              <div className="h-9 w-9 shrink-0 rounded-full bg-[var(--bg-inset)]" />
              <div className="grid flex-1 gap-1.5">
                <div className="h-3 w-3/5 rounded bg-[var(--bg-inset)]" />
                <div className="h-2.5 w-2/5 rounded bg-[var(--bg-inset)]" />
              </div>
            </div>
          ))}
        </div>
      ) : error ? (
        <div className="card p-8 text-center text-sm text-[var(--text-3)]" data-testid="org-changes-error">
          {error.includes('404') ? '组织不存在或你还不是成员' : error}
          {!error.includes('404') && (
            <button type="button" className="btn ml-3 px-3 py-1 text-xs" onClick={() => void loadOrgs()}>
              重试
            </button>
          )}
        </div>
      ) : filtered.length === 0 ? (
        <div className="card p-10 text-center" data-testid="org-changes-empty">
          <div className="text-sm text-[var(--text-2)]">{hasAnyFilter ? '没有符合筛选条件的记录' : '还没有改动记录'}</div>
          {!hasAnyFilter && (
            <div className="mt-1.5 text-xs text-[var(--text-3)]">
              组织内创建 / 更新流程、数据源、表单等资源后，这里会自动出现人话摘要
            </div>
          )}
        </div>
      ) : (
        /* 时间线：左侧轴线贯穿，头像节点 + 摘要卡片 */
        <ol className="relative grid" data-testid="org-changes-timeline">
          {filtered.map((c) => (
            <li key={c.id} className="relative flex gap-3 pb-4 last:pb-0" data-testid={`org-changes-row-${c.id}`}>
              {/* 轴线段（最后一条不画） */}
              <span
                aria-hidden
                className="absolute left-[18px] top-[40px] bottom-[-4px] w-px bg-[var(--border)] last:hidden"
              />
              {/* 头像节点 */}
              <span
                className={`relative z-10 mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[13px] font-medium ring-2 ring-[var(--bg)] ${avatarColor(c.actor_id ?? 0)}`}
              >
                {avatarChar(actorName(c))}
              </span>
              {/* 内容卡 */}
              <div className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--bg-inset)]/40 px-3.5 py-2.5 transition-colors hover:bg-[var(--bg-inset)]">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="truncate text-[13px] font-medium text-[var(--text)]">{actorName(c)}</span>
                  <span className={ENTITY_BADGE[c.entity_type] || 'badge'}>{ENTITY_LABEL[c.entity_type] || c.entity_type}</span>
                  <span className="text-[11px] text-[var(--text-3)]">{ACTION_LABEL[c.action] || c.action}</span>
                  <span className="ml-auto whitespace-nowrap text-[11px] text-[var(--text-3)]" title={fmtRelative(c.created_at)}>
                    {fmtRelative(c.created_at)}
                  </span>
                </div>
                <div className="mt-1 break-words text-xs leading-relaxed text-[var(--text-2)]">{c.summary || '（无摘要）'}</div>
                {c.diff && Object.keys(c.diff).length > 0 && (
                  <details className="mt-1.5">
                    <summary className="cursor-pointer select-none text-[11px] text-(--accent)">字段级变更</summary>
                    <pre className="mt-1 overflow-x-auto rounded-lg bg-[var(--bg-inset)] p-2 text-[11px] leading-relaxed text-[var(--text-3)]">
                      {JSON.stringify(c.diff, null, 2)}
                    </pre>
                  </details>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}

      {/* 无组织空态（未登录由 401 兜底跳登录页处理） */}
      {orgs !== null && orgs.length === 0 && !error && (
        <div className="card mt-4 p-10 text-center" data-testid="org-changes-no-org">
          <div className="text-sm text-[var(--text-2)]">你还没有加入任何组织</div>
          <div className="mt-1.5 text-xs text-[var(--text-3)]">接受邀请入组后即可查看组织改动记录</div>
          <button type="button" className="btn mx-auto mt-4 px-4 py-1.5 text-xs" onClick={() => toast.success('请通过邀请链接加入组织')}>
            如何加入组织？
          </button>
        </div>
      )}
    </div>
  )
}
