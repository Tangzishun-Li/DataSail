import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { flowApi } from '../api/client'
import { bindTemplateDatasource, getTemplate, SALES_CSV } from '../lib/templates'
import { toast } from '../lib/toast'
import ImportEntry from './ImportEntry'

/** A fresh personal workspace can run this example without connecting a database. */
export default function FirstFlow() {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [columns, ...orders] = SALES_CSV

  async function createExample() {
    const template = getTemplate('csv-quick-analysis')
    if (!template) return toast.error('找不到 CSV 快速分析模板')
    setBusy(true)
    try {
      const flow = await flowApi.create({
        name: template.name,
        description: template.description,
        dsl: bindTemplateDatasource(template, null),
      })
      navigate(`/flows/${flow.id}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '创建示例失败，请重试')
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 md:px-8 md:py-12" data-testid="dashboard-page">
      <h1 className="mb-5 text-xl font-bold">工作台</h1>
      <section className="card grid items-center gap-7 overflow-hidden rounded-2xl! p-6 md:grid-cols-[1.15fr_1fr] md:p-10">
        <div>
          <span className="badge badge-blue">第一个流程</span>
          <h2 className="mt-4 text-xl font-bold leading-snug md:text-2xl">从一张表开始</h2>
          <p className="mt-3 max-w-md text-[14px] leading-6 text-(--text-2)">
            选出需要的列，整理成可重复使用的流程。<br />可以直接带上你的文件，或用四行订单算一遍销售额。
          </p>
          <div className="mt-6 flex flex-wrap gap-2.5">
            <ImportEntry className="min-h-10" />
            <button className="btn min-h-10" onClick={createExample} disabled={busy}>
              {busy ? '正在创建…' : '创建 CSV 示例'}
            </button>
          </div>
          <div className="mt-3 text-xs text-(--text-2)">支持 .xlsx、.xlsm 和 .csv，单个文件最多 10 MB。</div>
        </div>
        <div className="overflow-hidden rounded-xl border border-(--border) bg-(--bg1)">
          <table className="w-full text-right text-sm tabular-nums">
            <caption className="bg-(--accent-soft) px-4 py-3 text-left text-xs font-medium text-(--text-info)">示例订单 · CSV</caption>
            <thead>
              <tr>{columns.map((col) => <th key={col} className="px-4 py-3 text-xs text-(--text-2) first:text-left">{col}</th>)}</tr>
            </thead>
            <tbody>
              {orders.map((row, index) => (
                <tr key={index} className="border-t border-(--border)">
                  {row.map((value, i) => <td key={columns[i]} className="px-4 py-2.5 first:text-left">{value}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <nav aria-label="更多起点" className="mt-5 flex flex-wrap gap-x-6 gap-y-3 px-1 text-sm text-(--text-info)">
        <Link className="hover:underline" to="/flows?new=1" data-testid="btn-new-flow">新建空白流程</Link>
        <Link className="hover:underline" to="/datasources">连接数据库</Link>
        <Link className="hover:underline" to="/files">已有文件</Link>
        <Link className="hover:underline" to="/forms">收集表单</Link>
      </nav>
    </div>
  )
}
