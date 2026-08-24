// 顶栏组织切换器（orgspace P3-F）——下拉：个人空间 + 我参与的组织 + 新建组织入口。
// 选中即写 localStorage.current_org_id 并刷新页面数据（00 文档 §7：切组织 = 改存储 + 刷新）。
// UI 沿用现有设计系统 token（--bg2/--bg3/--border/--accent 等，与 UserChip/NotificationCenter 同风格）。
import { useEffect, useRef, useState } from 'react'

import {
  getCurrentOrgId,
  setCurrentOrgId,
  getToken,
} from '../api/client'
import { orgsApi, type Org, type OrgRole } from '../api/orgs'

/** 角色中文徽标文案与配色（角色字面量冻结 owner/admin/editor/viewer） */
const ROLE_LABEL: Record<OrgRole, string> = {
  owner: '所有者',
  admin: '管理员',
  editor: '编辑者',
  viewer: '只读',
}

/** 未登录不渲染；加载失败静默收起为个人空间 chip（后端未升级到 orgspace 时零破坏）。 */
export default function OrgSwitcher() {
  const [open, setOpen] = useState(false)
  const [orgs, setOrgs] = useState<Org[] | null>(null)
  /* null = 个人空间（与 localStorage 语义一致） */
  const currentId = getCurrentOrgId()
  const rootRef = useRef<HTMLDivElement>(null)
  const createNameRef = useRef<HTMLInputElement>(null)

  /* 有登录态才拉列表；失败静默降级（orgspace 后端未就绪时下拉只剩个人空间+新建入口） */
  useEffect(() => {
    if (!getToken()) return
    let alive = true
    orgsApi
      .list()
      .then((r) => {
        if (alive) setOrgs(r.orgs)
      })
      .catch(() => {
        if (alive) setOrgs([])
      })
    return () => {
      alive = false
    }
  }, [])

  /* 点外部关闭 + Esc 关闭 */
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  /* 打开时聚焦新建输入框（若处于新建态） */
  useEffect(() => {
    if (open && createNameRef.current) createNameRef.current.focus()
  }, [open])

  /** 切换上下文：写 localStorage 后整页 reload——已挂载页面全部以新上下文重新拉取 */
  const switchTo = (orgId: number | null) => {
    if (orgId === currentId) {
      setOpen(false)
      return
    }
    setCurrentOrgId(orgId)
    window.location.reload()
  }

  const loading = orgs === null

  return (
    <div ref={rootRef} className="relative">
      {/* 触发钮：当前上下文名 + 角色徽标 + 展开箭头 */}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title="切换个人空间 / 组织"
        className="flex max-w-[180px] items-center gap-1.5 rounded-lg border border-(--border-soft) bg-(--bg2)/80 px-2.5 py-[6px] text-[12px] font-medium text-(--text) transition-colors hover:bg-(--bg3)"
      >
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
          <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
        <span className="truncate">{currentLabel(orgs, currentId)}</span>
        {currentRole(orgs, currentId) && (
          <span className="shrink-0 rounded-full bg-(--accent-soft) px-1.5 py-px text-[10px] text-(--accent-hover)">
            {ROLE_LABEL[currentRole(orgs, currentId)!]}
          </span>
        )}
        <svg
          width="10"
          height="10"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden
          className={`shrink-0 text-(--text-3) transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {open && (
        <div
          role="listbox"
          aria-label="切换组织"
          className="absolute right-0 top-[calc(100%+6px)] z-50 w-[240px] overflow-hidden rounded-xl border border-(--border) bg-(--bg-panel) shadow-(--shadow-high)"
        >
          {/* 个人空间：恒在首位，选中态打勾 */}
          <MenuItem selected={currentId === null} onClick={() => switchTo(null)}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <circle cx="12" cy="8" r="4" />
              <path d="M4 21v-1a7 7 0 0 1 13-3.5" />
            </svg>
            <span className="flex-1 truncate">个人空间</span>
            {currentId === null && <CheckIcon />}
          </MenuItem>

          {/* 我参与的组织（按 id 稳定排序；加载中给占位行避免跳动） */}
          {loading ? (
            <div className="px-3 py-2 text-[11px] text-(--text-3)">加载中…</div>
          ) : (
            orgs!.map((o) => (
              <MenuItem key={o.id} selected={o.id === currentId} onClick={() => switchTo(o.id)}>
                <span className="truncate">{o.name}</span>
                {o.my_role && (
                  <span className="ml-auto shrink-0 rounded-full bg-(--bg3) px-1.5 py-px text-[10px] text-(--text-3)">
                    {ROLE_LABEL[o.my_role]}
                  </span>
                )}
                {o.id === currentId && <CheckIcon />}
              </MenuItem>
            ))
          )}

          <CreateOrgRow
            inputRef={createNameRef}
            onCreated={(org) => {
              /* 建组即选中（创建者自动成为 owner），刷新进入组织上下文 */
              setCurrentOrgId(org.id)
              window.location.reload()
            }}
          />
        </div>
      )}
    </div>
  )
}

/* 当前上下文展示名：无列表数据/未登录时按 localStorage 兜底 */
function currentLabel(orgs: Org[] | null, currentId: number | null): string {
  if (currentId === null) return '个人空间'
  const hit = orgs?.find((o) => o.id === currentId)
  return hit?.name ?? `组织 #${currentId}`
}

function currentRole(orgs: Org[] | null, currentId: number | null): OrgRole | null {
  if (currentId === null) return null
  return orgs?.find((o) => o.id === currentId)?.my_role ?? null
}

/* 下拉行通用容器：整行可点、高度 ≥36px、hover/选中态走设计 token */
function MenuItem({
  selected,
  onClick,
  children,
}: {
  selected: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      onClick={onClick}
      className={`flex min-h-[36px] w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] transition-colors ${
        selected
          ? 'bg-(--accent-soft) text-(--text)'
          : 'text-(--text-2) hover:bg-(--bg3) hover:text-(--text)'
      }`}
    >
      {children}
    </button>
  )
}

const CheckIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="shrink-0 text-(--ok)">
    <polyline points="20 6 9 17 4 12" />
  </svg>
)

/* 底部「新建组织」行：内联输入 + 提交，成功回调交给父级选中并刷新。
   Esc 收起输入；空名/请求中禁用提交。 */
function CreateOrgRow({
  onCreated,
  inputRef,
}: {
  onCreated: (org: Org) => void
  inputRef: React.RefObject<HTMLInputElement | null>
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const submit = async () => {
    const n = name.trim()
    if (!n || busy) return
    setBusy(true)
    setErr('')
    try {
      const org = await orgsApi.create(n)
      onCreated(org)
    } catch (e) {
      setErr(e instanceof Error ? e.message : '创建失败')
      setBusy(false)
    }
  }

  if (!editing) {
    return (
      <button
        type="button"
        onClick={() => setEditing(true)}
        className="flex min-h-[36px] w-full items-center gap-2 border-t border-(--border-soft) px-3 py-2 text-left text-[12.5px] text-(--accent-hover) transition-colors hover:bg-(--bg3)"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
          <line x1="12" y1="5" x2="12" y2="19" />
          <line x1="5" y1="12" x2="19" y2="12" />
        </svg>
        新建组织
      </button>
    )
  }

  return (
    <div className="border-t border-(--border-soft) p-2">
      <div className="flex items-center gap-1.5">
        <input
          ref={inputRef}
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void submit()
            if (e.key === 'Escape') {
              setEditing(false)
              setName('')
              setErr('')
            }
          }}
          maxLength={128}
          placeholder="组织名称"
          disabled={busy}
          className="h-8 min-w-0 flex-1 rounded-lg border border-(--border) bg-(--bg2) px-2.5 text-[12px] text-(--text) outline-none placeholder:text-(--text-3) focus:border-(--accent)"
        />
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!name.trim() || busy}
          className="btn btn-primary h-8 shrink-0 px-2.5 text-[11px] disabled:opacity-50"
        >
          {busy ? '创建中…' : '创建'}
        </button>
      </div>
      {err && <div className="mt-1 px-0.5 text-[11px] text-(--danger)">{err}</div>}
    </div>
  )
}
