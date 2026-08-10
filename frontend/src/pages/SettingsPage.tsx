import { useEffect, useRef, useState } from 'react'
import { authApi, backupApi, meApi, notifyMeUpdated, setMe } from '../api/client'
import { Segmented } from '../components/ui'
import { toast } from '../lib/toast'
import {
  CANVAS_ZOOM_OPTIONS,
  PAGE_SIZE_OPTIONS,
  getCanvasZoom,
  getPageSize,
  setCanvasZoom,
  setPageSize,
} from '../lib/prefs'
import type { CanvasZoomPref, PageSizePref } from '../lib/prefs'
import type { BackupExportPayload, BackupImportPreview } from '../types'

type Tab = 'profile' | 'security' | 'prefs' | 'backup'

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

/** 后端 422/409 的 detail 可能是逐条错误数组：统一转成可读的字符串列表 */
function fmtErr(err: any): string[] {
  const m = err?.message
  if (Array.isArray(m)) {
    return m.map((e: any) => {
      if (typeof e === 'string') return e
      const item = e?.item ? `${e.item}：` : ''
      return `${item}${e?.error || e?.message || '无效项'}`
    })
  }
  return [m || '操作失败']
}

export default function SettingsPage() {
  const [tab, setTab] = useState<Tab>('profile')

  /* ---------- Tab1 个人资料 ---------- */
  const [loaded, setLoaded] = useState(false)
  const [username, setUsername] = useState('')
  const [nickname, setNickname] = useState('')
  const [email, setEmail] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    authApi
      .me()
      .then((u) => {
        if (cancelled) return
        setUsername(u.username)
        setNickname(u.nickname ?? '')
        setEmail(u.email ?? '')
        setLoaded(true)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载资料失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmedNick = nickname.trim()
    const trimmedEmail = email.trim()
    if (trimmedEmail && !EMAIL_RE.test(trimmedEmail)) {
      toast.error('邮箱格式不正确，请检查后重试')
      return
    }
    if (trimmedNick.length > 64) {
      toast.error('昵称最长 64 个字符')
      return
    }
    setSaving(true)
    try {
      const me = await meApi.update({ nickname: trimmedNick, email: trimmedEmail })
      setMe({ id: me.id, username: me.username, nickname: me.nickname, email: me.email, is_admin: me.is_admin })
      notifyMeUpdated() // 顶栏 UserChip 即时刷新
      setNickname(me.nickname ?? '')
      setEmail(me.email ?? '')
      toast.success('资料已保存')
    } catch (err: any) {
      toast.error(err.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  /* ---------- Tab2 安全：修改密码 ---------- */
  const [oldPwd, setOldPwd] = useState('')
  const [newPwd, setNewPwd] = useState('')
  const [confirmPwd, setConfirmPwd] = useState('')
  const [changing, setChanging] = useState(false)

  const changePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!oldPwd) {
      toast.error('请输入当前密码')
      return
    }
    if (newPwd.length < 6) {
      toast.error('新密码至少 6 位')
      return
    }
    if (newPwd !== confirmPwd) {
      toast.error('两次输入的新密码不一致')
      return
    }
    if (newPwd === oldPwd) {
      toast.error('新密码不能与当前密码相同')
      return
    }
    setChanging(true)
    try {
      await meApi.changePassword(oldPwd, newPwd)
      setOldPwd('')
      setNewPwd('')
      setConfirmPwd('')
      toast.success('密码已修改，请使用新密码登录')
    } catch (err: any) {
      toast.error(err.message || '修改失败')
    } finally {
      setChanging(false)
    }
  }

  /* ---------- Tab3 偏好（localStorage，立即生效） ---------- */
  const [pageSize, setPageSizeState] = useState<PageSizePref>(getPageSize)
  const [canvasZoom, setCanvasZoomState] = useState<CanvasZoomPref>(getCanvasZoom)

  const onPageSize = (v: PageSizePref) => {
    setPageSize(v)
    setPageSizeState(v)
    toast.success(`列表每页条数已设为 ${v}`)
  }

  const onCanvasZoom = (v: CanvasZoomPref) => {
    setCanvasZoom(v)
    setCanvasZoomState(v)
    const label = CANVAS_ZOOM_OPTIONS.find((o) => o.value === v)?.label ?? v
    toast.success(`画布默认缩放已设为「${label}」`)
  }

  /* ---------- Tab4 数据备份/恢复（J1 全量导出导入） ---------- */
  const [exporting, setExporting] = useState(false)
  const importRef = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState(false)
  const [pending, setPending] = useState<BackupExportPayload | null>(null)
  const [pendingFileName, setPendingFileName] = useState('')
  const [preview, setPreview] = useState<BackupImportPreview['preview'] | null>(null)
  const [importErrors, setImportErrors] = useState<string[]>([])
  const [mode, setMode] = useState<'error' | 'overwrite'>('error')

  const onExport = async () => {
    setExporting(true)
    try {
      const payload = await backupApi.export()
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `datasail-backup-${new Date().toISOString().slice(0, 10)}.json`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${payload.flows.length} 流程 / ${payload.datasources.length} 数据源 / ${payload.schedules.length} 定时任务`)
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    } finally {
      setExporting(false)
    }
  }

  const runDryRun = async (data: BackupExportPayload) => {
    setImportErrors([])
    setPreview(null)
    try {
      const r = await backupApi.preview(data)
      setPreview(r.preview)
    } catch (err: any) {
      setImportErrors(fmtErr(err))
    }
  }

  const onPickFile = async (file: File | undefined) => {
    if (!file) return
    try {
      const data = JSON.parse(await file.text()) as BackupExportPayload
      if (data.format !== 'datasail-backup') {
        setImportErrors(['不是 DataSail 备份文件（请选择设置页导出的 JSON 备份）'])
        setPending(null)
        setPreview(null)
        return
      }
      setPending(data)
      setPendingFileName(file.name)
      setMode('error')
      await runDryRun(data)
    } catch (err: any) {
      setPending(null)
      setPreview(null)
      setImportErrors([err instanceof SyntaxError ? '文件不是有效的 JSON，请检查备份文件' : (err.message || '读取文件失败')])
    } finally {
      if (importRef.current) importRef.current.value = ''
    }
  }

  const onConfirmImport = async () => {
    if (!pending) return
    const c = preview?.counts.conflict
    const conflictNames = [
      ...(c && c.flows ? [`${c.flows} 流程`] : []),
      ...(c && c.datasources ? [`${c.datasources} 数据源`] : []),
      ...(c && c.schedules ? [`${c.schedules} 定时任务`] : []),
    ].join('、')
    if (c && (c.flows + c.datasources + c.schedules) > 0 && mode === 'error') {
      toast.error(`存在 ${conflictNames} 名称冲突，请选择「覆盖」后重试，或先处理现有资源`)
      return
    }
    setImporting(true)
    try {
      const r = await backupApi.import(pending, mode)
      const created = `${r.created.flows} 流程 / ${r.created.datasources} 数据源 / ${r.created.schedules} 定时任务`
      const overwritten = r.overwritten.flows + r.overwritten.datasources + r.overwritten.schedules
      toast.success(
        `恢复完成：新建 ${created}${overwritten ? `，覆盖 ${overwritten} 项` : ''}${r.warnings.length ? `，${r.warnings.length} 条提示` : ''}`
      )
      setPending(null)
      setPendingFileName('')
      setPreview(null)
      setImportErrors([])
    } catch (err: any) {
      toast.error(`恢复失败：${fmtErr(err).join('；')}`)
    } finally {
      setImporting(false)
    }
  }

  const counts = preview?.counts
  const conflictTotal = counts ? counts.conflict.flows + counts.conflict.datasources + counts.conflict.schedules : 0
  const overwriteTotal = counts ? counts.overwrite.flows + counts.overwrite.datasources + counts.overwrite.schedules : 0
  const previewWarnings = preview?.warnings ?? []

  return (
    <div className="mx-auto max-w-3xl p-6">
      <h1 className="text-lg font-bold text-[var(--text)]">设置</h1>
      <p className="mb-5 mt-0.5 text-xs text-[var(--text-3)]">
        管理个人资料、登录密码与界面偏好。修改密码后无需重新登录，现有会话保持有效。
      </p>

      <div className="mb-5">
        <Segmented<Tab>
          value={tab}
          onChange={setTab}
          options={[
            { value: 'profile', label: '个人资料' },
            { value: 'security', label: '安全' },
            { value: 'prefs', label: '偏好' },
            { value: 'backup', label: '数据备份' },
          ]}
        />
      </div>

      {tab === 'profile' && (
        <form onSubmit={saveProfile} className="card grid gap-4 p-5">
          <div>
            <span className="label mb-1.5 block">用户名（不可修改）</span>
            <input className="input opacity-60" value={username} readOnly disabled placeholder="加载中…" />
          </div>
          <div>
            <span className="label mb-1.5 block">昵称</span>
            <input
              className="input"
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
              maxLength={64}
              placeholder="显示在导航栏的名字，留空则显示用户名"
              disabled={!loaded}
            />
          </div>
          <div>
            <span className="label mb-1.5 block">邮箱</span>
            <input
              className="input"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              maxLength={128}
              placeholder="用于账号联系，全系统唯一"
              disabled={!loaded}
            />
          </div>
          <div className="flex items-center gap-3">
            <button type="submit" className="btn btn-primary" disabled={saving || !loaded}>
              {saving ? '保存中…' : '保存'}
            </button>
            <span className="text-xs text-[var(--text-3)]">保存后导航栏即时显示新昵称</span>
          </div>
        </form>
      )}

      {tab === 'security' && (
        <form onSubmit={changePassword} className="card grid gap-4 p-5">
          <div>
            <span className="label mb-1.5 block">当前密码</span>
            <input
              className="input"
              type="password"
              value={oldPwd}
              onChange={(e) => setOldPwd(e.target.value)}
              placeholder="请输入当前密码"
              autoComplete="current-password"
            />
          </div>
          <div>
            <span className="label mb-1.5 block">新密码（至少 6 位）</span>
            <input
              className="input"
              type="password"
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="设置新密码"
              minLength={6}
              autoComplete="new-password"
            />
          </div>
          <div>
            <span className="label mb-1.5 block">确认新密码</span>
            <input
              className="input"
              type="password"
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              placeholder="再次输入新密码"
              minLength={6}
              autoComplete="new-password"
            />
          </div>
          <div className="flex items-center gap-3">
            <button type="submit" className="btn btn-primary" disabled={changing}>
              {changing ? '修改中…' : '修改密码'}
            </button>
            <span className="text-xs text-[var(--text-3)]">修改成功后当前登录不失效</span>
          </div>
        </form>
      )}

      {tab === 'prefs' && (
        <div className="grid gap-4">
          <div className="card grid gap-3 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-[13px] font-medium text-[var(--text)]">列表每页条数</div>
                <div className="mt-0.5 text-xs text-[var(--text-3)]">流程列表分页显示，超过设定条数时分页</div>
              </div>
              <Segmented<PageSizePref>
                value={pageSize}
                onChange={onPageSize}
                options={PAGE_SIZE_OPTIONS.map((n) => ({ value: n, label: `${n} 条` }))}
              />
            </div>
          </div>
          <div className="card grid gap-3 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-[13px] font-medium text-[var(--text)]">画布默认缩放</div>
                <div className="mt-0.5 text-xs text-[var(--text-3)]">
                  打开流程编辑器时的初始视图；「记忆视口」恢复每个流程上次的位置与缩放
                </div>
              </div>
              <Segmented<CanvasZoomPref> value={canvasZoom} onChange={onCanvasZoom} options={CANVAS_ZOOM_OPTIONS} />
            </div>
          </div>
        </div>
      )}

      {tab === 'backup' && (
        <div className="grid gap-4">
          {/* 导出 */}
          <div className="card grid gap-3 p-5">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">导出备份</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                导出全部可见流程（含版本历史）、数据源连接配置与定时任务为 JSON 文件。数据源密码仅含加密密文
                （同实例恢复即用），不导出明文；API Key 与用户密码一律不包含。
              </div>
            </div>
            <div className="flex items-center gap-3">
              <button className="btn btn-primary" onClick={onExport} disabled={exporting}>
                {exporting ? '导出中…' : '导出 JSON 备份'}
              </button>
              <span className="text-xs text-[var(--text-3)]">建议定期导出并妥善保管（如迁移、换机前）</span>
            </div>
          </div>

          {/* 导入 */}
          <div className="card grid gap-3 p-5">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">恢复备份</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                选择备份文件后先预览将导入的内容，确认后再恢复。名称冲突时可选择「报错」或「覆盖同名资源」；
                恢复只新增/覆盖，不删除现有数据。
              </div>
            </div>
            <input
              ref={importRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => onPickFile(e.target.files?.[0])}
            />
            <div className="flex items-center gap-3">
              <button className="btn" onClick={() => importRef.current?.click()} disabled={importing}>
                选择备份文件…
              </button>
              {pendingFileName && <span className="text-xs text-[var(--text-3)]">{pendingFileName}</span>}
            </div>

            {importErrors.length > 0 && (
              <div className="rounded border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-500">
                <div className="mb-1 font-medium">备份校验未通过（未做任何改动）：</div>
                <ul className="list-disc space-y-0.5 pl-4">
                  {importErrors.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              </div>
            )}

            {preview && counts && (
              <div className="grid gap-3">
                <div className="rounded border border-[var(--border)] bg-[var(--bg-2)]/60 p-3 text-xs text-[var(--text-2)]">
                  <div className="font-medium text-[var(--text)]">导入预览</div>
                  <div className="mt-1.5">
                    将新建 <b className="text-[var(--text)]">{counts.create.flows}</b> 流程 /{' '}
                    <b className="text-[var(--text)]">{counts.create.datasources}</b> 数据源 /{' '}
                    <b className="text-[var(--text)]">{counts.create.schedules}</b> 定时任务
                    {overwriteTotal > 0 && (
                      <>
                        {' '}；将覆盖 <b className="text-amber-500">{overwriteTotal}</b> 项同名资源
                      </>
                    )}
                    {conflictTotal > 0 && (
                      <div className="mt-1 text-amber-500">
                        存在 <b>{conflictTotal}</b> 项名称冲突（{counts.conflict.flows} 流程 / {counts.conflict.datasources}{' '}
                        数据源 / {counts.conflict.schedules} 定时任务），需选择冲突处理方式
                      </div>
                    )}
                  </div>
                  {previewWarnings.length > 0 && (
                    <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[var(--text-3)]">
                      {previewWarnings.slice(0, 5).map((w, i) => (
                        <li key={i}>{w.message}</li>
                      ))}
                      {previewWarnings.length > 5 && <li>…共 {previewWarnings.length} 条提示</li>}
                    </ul>
                  )}
                </div>

                {conflictTotal > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-[var(--text-3)]">名称冲突处理：</span>
                    <Segmented<'error' | 'overwrite'>
                      value={mode}
                      onChange={setMode}
                      options={[
                        { value: 'error', label: '报错' },
                        { value: 'overwrite', label: '覆盖同名资源' },
                      ]}
                    />
                  </div>
                )}

                <div className="flex items-center gap-3">
                  <button className="btn btn-primary" onClick={onConfirmImport} disabled={importing}>
                    {importing ? '恢复中…' : '确认恢复'}
                  </button>
                  <span className="text-xs text-[var(--text-3)]">恢复不删除任何现有数据，覆盖仅更新同名资源</span>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
