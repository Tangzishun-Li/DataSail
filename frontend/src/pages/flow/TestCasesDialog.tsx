/* Run 13：测试用例集弹窗（保存参数集 + 期望输出，一键回归）。
 * 从 FlowEditorPage 拆出（A6 结构优化）。 */
import { useEffect, useState } from 'react'
import { Modal } from '../../components/ui'
import { testcaseApi } from '../../api/client'

/* ============ Run 13：测试用例集弹窗（保存参数集 + 期望输出，一键回归） ============ */

export type TestCaseItem = { id: number; name: string; params: Record<string, any>; expected: any; created_at: string | null }

export function TestCasesDialog({
  flowId,
  currentParams,
  currentOutput,
  onClose,
  flash,
}: {
  flowId: number
  currentParams: Record<string, any>
  currentOutput: any
  onClose: () => void
  flash: (ok: boolean, text: string) => void
}) {
  const [cases, setCases] = useState<TestCaseItem[] | null>(null)
  const [name, setName] = useState('')
  const [saving, setSaving] = useState(false)
  const [regressing, setRegressing] = useState(false)
  const [result, setResult] = useState<{ total: number; passed: number; failed: number; results: any[] } | null>(null)
  const [err, setErr] = useState('')

  const load = async () => {
    setErr('')
    try {
      setCases(await testcaseApi.list(flowId))
    } catch (e: any) {
      setErr(e.message || '加载失败')
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  const saveCurrent = async () => {
    const n = name.trim()
    if (!n) {
      setErr('请输入用例名称')
      return
    }
    setSaving(true)
    setErr('')
    try {
      await testcaseApi.create(flowId, { name: n, params: currentParams, expected: currentOutput ?? undefined })
      setName('')
      flash(true, `已保存测试用例「${n}」（含当前参数与期望输出）`)
      await load()
    } catch (e: any) {
      setErr(e.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const runAll = async () => {
    setRegressing(true)
    setErr('')
    try {
      const r = await testcaseApi.runAll(flowId)
      setResult(r)
      flash(true, `回归完成：${r.passed}/${r.total} 通过`)
    } catch (e: any) {
      setErr(e.message || '回归失败')
    } finally {
      setRegressing(false)
    }
  }

  const runOne = async (id: number) => {
    setErr('')
    try {
      const r = await testcaseApi.run(id)
      const label = r.pass ? '通过' : `失败：${r.detail || r.error || ''}`
      flash(r.pass, `用例「${r.name}」${label}`)
    } catch (e: any) {
      setErr(e.message || '运行失败')
    }
  }

  const removeCase = async (id: number) => {
    try {
      await testcaseApi.remove(id)
      await load()
    } catch (e: any) {
      setErr(e.message || '删除失败')
    }
  }

  return (
    <Modal title="测试用例集（保存参数 + 期望输出，一键回归）" width={760} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          把当前试运行参数和输出保存为「用例」；流程改动后用「一键回归」对比，任何行为变化立即暴露。
        </p>
        {err && <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{err}</div>}

        {/* 保存当前试运行 */}
        <div className="flex gap-2 rounded-md border border-[#333338] bg-[#232327] p-3">
          <input
            className="input min-w-0 flex-1 text-xs"
            placeholder="用例名称（如：默认参数、北上广过滤）"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <button onClick={saveCurrent} disabled={saving} className="btn btn-primary shrink-0 text-[11px]">
            {saving ? '保存中…' : '保存当前参数+输出'}
          </button>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-[#6f6f78]">
          <span>当前参数：{Object.keys(currentParams).length ? Object.keys(currentParams).join(', ') : '（无）'}</span>
          <span>·</span>
          <span>当前输出：{currentOutput?.count ?? 0} 条（保存后作为期望值）</span>
        </div>

        <div className="flex items-center gap-2">
          <button onClick={runAll} disabled={regressing || !cases?.length} className="btn btn-primary text-[11px]">
            {regressing ? '回归中…' : `一键回归（${cases?.length ?? 0} 个用例）`}
          </button>
          {result && (
            <span className="text-[11px]">
              <span className="text-[#86efac]">{result.passed} 通过</span>
              <span className="mx-1 text-[#6f6f78]">/</span>
              <span className="text-[#fca5a5]">{result.failed} 失败</span>
              <span className="ml-1 text-[#6f6f78]">共 {result.total} 个</span>
            </span>
          )}
        </div>

        {/* 用例列表 */}
        {cases === null && <div className="py-4 text-center text-xs text-[#6f6f78]">加载中…</div>}
        {cases !== null && cases.length === 0 && (
          <div className="rounded-md border border-dashed border-[#333338] p-6 text-center text-xs text-[#6f6f78]">
            还没有用例。先点「试运行」，再用上方输入框保存当前参数与输出。
          </div>
        )}
        {cases !== null && cases.length > 0 && (
          <div className="max-h-[40vh] overflow-y-auto rounded-md border border-[#333338]">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[#333338] bg-[#232327] text-[10px] uppercase tracking-wider text-[#6f6f78]">
                  <th className="px-3 py-2 font-medium">用例</th>
                  <th className="px-3 py-2 font-medium">参数</th>
                  <th className="px-3 py-2 font-medium">期望行数</th>
                  <th className="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.id} className="border-b border-[#26262b] last:border-0">
                    <td className="max-w-[160px] truncate px-3 py-2" title={c.name}>
                      {c.name}
                    </td>
                    <td className="max-w-[200px] truncate px-3 py-2 font-mono text-[10px] text-[#a1a1aa]" title={JSON.stringify(c.params)}>
                      {Object.keys(c.params || {}).join(', ') || '—'}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">
                      {Array.isArray(c.expected) ? c.expected.length : c.expected?.count ?? '—'}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2">
                      <button onClick={() => runOne(c.id)} className="btn px-2 py-1 text-[10px]">
                        运行
                      </button>
                      <button onClick={() => removeCase(c.id)} className="btn btn-ghost px-2 py-1 text-[10px] text-[#f87171]">
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* 回归结果明细 */}
        {result && result.results.length > 0 && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
            <div className="label !mb-1.5">回归明细</div>
            <div className="space-y-1">
              {result.results.map((r) => (
                <div key={r.id} className="flex items-baseline gap-2 text-[11px]">
                  <span className={r.pass ? 'text-[#86efac]' : 'text-[#fca5a5]'}>{r.pass ? '✓' : '✗'}</span>
                  <span className="shrink-0 text-[#d4d4d8]">{r.name}</span>
                  {r.error ? (
                    <span className="truncate text-[#fca5a5]" title={r.error}>{r.error}</span>
                  ) : (
                    <span className="truncate text-[#a1a1aa]" title={r.detail}>{r.detail}</span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}
