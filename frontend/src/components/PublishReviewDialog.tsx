import { useEffect, useRef, useState } from 'react'
import { ApiError, flowApi, type PublishPlan } from '../api/client'
import type { FlowDSL } from '../types'
import GuideLink from './GuideLink'
import { VersionCallTable } from './VersionActivity'
import { Modal } from './ui'

type ReviewProps = {
  flowId: number
  flowName: string
  expectedRevision?: string
  stagedDraft?: FlowDSL
  sourceVersion?: string
  onConfirm: (note?: string, expectedPlan?: string) => Promise<void>
  onClose: () => void
  onPreviewError?: (error: unknown) => void
}

function NodeChanges({ changes: c }: { changes: PublishPlan['changes'] }) {
  const sets = [
    ['新增', c.added, 'text-(--text-ok)'],
    ['调整', c.modified, 'text-(--text-info)'],
    ['移除', c.removed, 'text-(--text-danger)'],
  ] as const
  return (
    <section className="space-y-2.5" aria-label="与上次发布相比">
      <div className="grid grid-cols-3 items-start gap-2">
        {sets.map(([label, names, color]) => (
          <details key={label} className="min-w-0 rounded-lg border border-(--border) bg-(--bg2)">
            <summary className={`px-2.5 py-2 ${names.length ? 'cursor-pointer' : 'pointer-events-none list-none'}`}>
              {label} <strong className={`ml-0.5 text-base tabular-nums ${names.length ? color : 'text-(--text-3)'}`}>{names.length}</strong>
              <span className="max-sm:sr-only"> 个节点</span>
            </summary>
            {!!names.length && <ul className="max-h-32 overflow-y-auto px-3 pb-2">
              {names.map((name, i) => <li className="break-all py-0.5" key={i}>{name}</li>)}
            </ul>}
          </details>
        ))}
      </div>
      {(c.edges_added + c.edges_modified + c.edges_removed > 0) && (
        <p className="flex flex-wrap gap-x-3 text-(--text-2)">
          <span>连线</span>
          {!!c.edges_added && <span>新增 {c.edges_added}</span>}
          {!!c.edges_modified && <span>调整 {c.edges_modified}</span>}
          {!!c.edges_removed && <span>移除 {c.edges_removed}</span>}
        </p>
      )}
      {c.outputs_dynamic ? <p className="text-(--text-2)">输出字段随运行结果确定</p> : (
        <>
          {!!c.outputs_added.length && <p className="break-all text-(--text-ok)">新增输出字段　{c.outputs_added.join('、')}</p>}
          {!!c.outputs_removed.length && <p className="break-all font-medium text-(--text-danger)">移除输出字段　{c.outputs_removed.join('、')}</p>}
        </>
      )}
    </section>
  )
}

function Scope({ plan: p }: { plan: PublishPlan }) {
  const latest = [...(p.share_active ? ['分享运行'] : []), ...(p.webhook_enabled ? ['Webhook'] : [])]
  return (
    <section className="divide-y divide-(--border) rounded-lg border border-(--border) px-3" aria-label="发布影响">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2.5">
        <span>开放接口</span>
        {p.archived || p.open_disabled
          ? <span className="text-(--text-warn)">{p.archived ? '流程已归档' : '保持下架'}</span>
          : <span>新增 {p.next_version} 版本地址</span>}
      </div>
      {!!latest.length && <p className="flex flex-wrap justify-between gap-1 py-2.5">
        <span>{latest.join('、')}</span><span>跟随 {p.next_version}</span>
      </p>}
      {!!p.schedules.length && <details open={p.schedules.length <= 3} className="py-2.5">
        <summary className="cursor-pointer">保持原版本的定时任务 · {p.schedules.length}</summary>
        <ul className="mt-1.5 max-h-36 overflow-y-auto">
          {p.schedules.map((s) => <li key={s.id} className="flex items-baseline justify-between gap-3 py-1 text-(--text-2)">
            <span className="break-all">{s.name}</span><span className="shrink-0">{!s.enabled && '已暂停 · '}{s.version}</span>
          </li>)}
        </ul>
      </details>}
      {!!p.downstream_schedules.length && <details className="py-2.5">
        <summary className="cursor-pointer">下游调用跟随 {p.next_version} · {p.downstream_schedules.length}</summary>
        <ul className="mt-1.5 max-h-36 overflow-y-auto text-(--text-2)">
          {p.downstream_schedules.map((s) => <li className="break-all py-1" key={s.id}>{s.name}{!s.enabled && ' · 已暂停'}</li>)}
        </ul>
      </details>}
      {!!p.subflows.length && <div className="py-2.5">
        <p className="font-medium">子流程 · {p.subflows.length}</p>
        <ul className="mt-1 max-h-36 overflow-y-auto">
          {p.subflows.map((s) => <li key={s.node_id} className="flex items-baseline justify-between gap-3 py-1">
            <span className="break-all">{s.label}</span>
            <span className={s.target_version ? 'shrink-0 text-(--text-info)' : 'shrink-0 text-(--text-warn)'}>
              {s.target_version ? `固定 ${s.target_version}` : '跟随草稿'}
            </span>
          </li>)}
        </ul>
      </div>}
      {!!p.protected_versions.length && <details className="py-2.5">
        <summary className="cursor-pointer">仍有引用，额外保留 {p.protected_versions.length} 个旧版本</summary>
        <ul className="mt-1.5 max-h-32 overflow-y-auto text-(--text-2)">
          {p.protected_versions.map((v) => <li className="py-1" key={v.version}>{v.version}　{v.reasons.join('、')}</li>)}
        </ul>
      </details>}
    </section>
  )
}

export default function PublishReviewDialog({
  flowId, flowName, sourceVersion, expectedRevision, stagedDraft, onClose, onConfirm, onPreviewError,
}: ReviewProps) {
  const [note, setNote] = useState('')
  const [plan, setPlan] = useState<PublishPlan>()
  const [legacy, setLegacy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const [acknowledged, setAcknowledged] = useState(false)
  const submitting = useRef(false)
  const currentRevision = useRef(expectedRevision)
  currentRevision.current = expectedRevision

  useEffect(() => {
    let active = true
    setLoading(true)
    setPlan(undefined)
    setLegacy(false)
    setError('')
    setAcknowledged(false)
    flowApi.publishPreview(flowId, {
      source_version: sourceVersion, expected_revision: currentRevision.current, dsl: stagedDraft,
    }).then((data) => {
      if (!active) return
      if (!data?.plan_revision || !data.changes || !data.next_version) throw new Error('未能读取发布影响')
      setPlan(data)
    }).catch((err) => {
      if (!active) return
      // 只有旧服务明确没有这个路由时才使用原来的确认方式。权限、版本和网络错误都必须中止。
      if (err instanceof ApiError && ((err.status === 404 && (err.body as { detail?: unknown })?.detail === 'Not Found') || err.status === 405)) {
        setLegacy(true)
        return
      }
      onPreviewError?.(err)
      setError(err instanceof Error ? err.message : '加载发布预览失败')
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [flowId, sourceVersion, stagedDraft, refresh, onPreviewError])

  const rollback = !!sourceVersion
  const needsAck = legacy || !!plan?.trim_versions.length
  const ready = (plan || legacy) && !error && !loading && !busy && (!needsAck || acknowledged)
  const close = () => { if (!submitting.current) onClose() }
  const submit = async () => {
    if (!ready || submitting.current) return
    submitting.current = true
    setBusy(true)
    try {
      await onConfirm(note.trim() || undefined, plan?.plan_revision)
    } catch (err) {
      setError(err instanceof Error ? err.message : '提交失败，请刷新预览后再试')
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  return (
    <Modal title={rollback ? '回滚并发布' : '发布预览'} width={660} onClose={close} stopKeyPropagation footer={
      <>
        <GuideLink topic="publish-review" title="查看版本指南" className="btn btn-ghost mr-auto">版本指南</GuideLink>
        <button type="button" className="btn" disabled={busy} onClick={close}>取消</button>
        {error ? (
          <button type="button" className="btn btn-primary" onClick={() => setRefresh((v) => v + 1)}>刷新预览</button>
        ) : (
          <button type="button" className="btn btn-primary" disabled={!ready} onClick={submit}>
            {busy ? '发布中…' : rollback ? '回滚并发布' : '确认发布'}{!busy && plan && ` ${plan.next_version}`}
          </button>
        )}
      </>
    }>
      <div className="space-y-3.5 text-[13px] leading-relaxed">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="break-all text-base font-semibold">{flowName}</h3>
          {plan && <span className="flex items-center gap-2 font-medium">
            {plan.current_version || '首次发布'} <span aria-hidden>→</span>
            <span className="rounded-md bg-(--accent)/10 px-2 py-0.5 text-sm text-(--text-info)">{plan.next_version}</span>
          </span>}
        </div>
        {rollback && <p className="rounded-lg bg-(--warn)/10 px-3 py-2 text-(--text-warn)">
          {sourceVersion} 的内容将替换当前草稿并立即发布。未保存的流程改动和未应用的 JSON 会丢失。
        </p>}
        {loading && <div className="py-6 text-center" role="status">正在核对发布影响…</div>}
        {plan && <><NodeChanges changes={plan.changes} /><Scope plan={plan} /></>}
        {needsAck && <div className="space-y-2 rounded-lg border border-(--danger)/30 bg-(--danger)/5 px-3 py-2.5">
          {legacy ? <p>当前服务不支持预览，无法核对旧版本和接口的保留情况。</p> : plan && <>
            <p className="font-medium text-(--text-danger)">将清理 {plan.trim_versions.length} 个旧版本，以下版本的接口会失效</p>
            <p className="max-h-24 overflow-y-auto break-words font-mono">{plan.trim_versions.join('、')}</p>
            {plan.trim_calls == null ? (
              <p>当前无法核对接口调用记录，请先与调用方确认。</p>
            ) : plan.trim_calls.length ? (
              <>
                <p className="font-medium">近 30 天有调用记录的待清理接口 · {plan.trim_calls.length}</p>
                <VersionCallTable flowId={flowId} calls={plan.trim_calls} compact />
              </>
            ) : <p>近 30 天未查到调用记录，低频或已清理历史的接口仍可能在用。</p>}
          </>}
          <label className="flex cursor-pointer items-center gap-2">
            <input type="checkbox" checked={acknowledged} disabled={busy} onChange={(e) => setAcknowledged(e.target.checked)} />
            {legacy ? '使用旧版服务继续发布' : '确认清理以上版本'}
          </label>
        </div>}
        <label className="block">
          <span className="mb-1.5 block font-medium">版本说明</span>
          <input className="input w-full" maxLength={500} disabled={busy} value={note}
            data-testid={rollback ? 'run42c-rollback-note' : 'run42c-publish-note'}
            placeholder={rollback ? `回滚至 ${sourceVersion}` : '可选'}
            onChange={(e) => setNote(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing && !e.repeat && !rollback && !needsAck) void submit()
            }} />
        </label>
        {error && <p className="break-words text-(--text-danger)" role="alert">{error}</p>}
      </div>
    </Modal>
  )
}
