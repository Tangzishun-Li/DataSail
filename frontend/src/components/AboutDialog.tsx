// 关于弹窗（O1）：产品名 / 当前版本（后端 /api/meta 单一来源，失败显示「未知」）/
// 前端构建版本（vite define 注入的 __APP_VERSION__，编译期来自 package.json）/
// 后端地址 /「检查更新」按钮（调 /api/meta/updates，结果走全局 Toast）。
import { useCallback, useEffect, useState } from 'react'
import { ApiError, getApiBase, metaApi } from '../api/client'
import type { AppMeta } from '../api/client'
import { toast } from '../lib/toast'
import { Modal } from './ui'

// vite.config.ts 的 define 注入：编译期从 package.json 读取
declare const __APP_VERSION__: string

/** 简单 semver 比较：支持 "0.2.0" / "v0.2.0" / "0.3"；a > b 返回 1。 */
function compareVersions(a: string, b: string): number {
  const pa = a.replace(/^v/i, '').split('.').map((n) => parseInt(n, 10) || 0)
  const pb = b.replace(/^v/i, '').split('.').map((n) => parseInt(n, 10) || 0)
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const da = pa[i] ?? 0
    const db = pb[i] ?? 0
    if (da !== db) return da > db ? 1 : -1
  }
  return 0
}

export default function AboutDialog({ onClose }: { onClose: () => void }) {
  const [meta, setMeta] = useState<AppMeta | null>(null)
  const [metaFailed, setMetaFailed] = useState(false)
  const [checking, setChecking] = useState(false)

  const loadMeta = useCallback(async () => {
    try {
      setMeta(await metaApi.get())
    } catch {
      setMetaFailed(true)
    }
  }, [])

  useEffect(() => {
    loadMeta()
  }, [loadMeta])

  const checkUpdates = async () => {
    setChecking(true)
    try {
      const info = await metaApi.updates()
      const current = meta?.version ?? ''
      if (current && compareVersions(info.latest_version, current) > 0) {
        toast.success(`发现新版本 v${info.latest_version}：请到发布渠道获取`)
      } else {
        toast.success('已是最新')
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 501) {
        toast.info('未配置更新源（UPDATE_URL）')
      } else {
        toast.error(err instanceof ApiError ? err.message : '检查更新失败：网络错误')
      }
    } finally {
      setChecking(false)
    }
  }

  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: '产品名', value: metaFailed ? '未知' : meta?.name || '未知' },
    { label: '当前版本', value: metaFailed ? '未知' : meta?.version || '未知', mono: true },
    { label: '前端构建版本', value: __APP_VERSION__, mono: true },
    { label: '后端地址', value: getApiBase() || '同源（当前页面）', mono: true },
  ]

  return (
    <Modal
      title="关于 DataSail 数帆"
      width={460}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30]">
            关闭
          </button>
          <button
            onClick={checkUpdates}
            disabled={checking}
            className="rounded-md bg-[#3b82f6] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[#2563eb] disabled:opacity-50"
          >
            {checking ? '检查中…' : '检查更新'}
          </button>
        </>
      }
    >
      <div className="space-y-2.5">
        <div className="overflow-hidden rounded-lg border border-[#333338]">
          {rows.map((r) => (
            <div
              key={r.label}
              className="flex items-center justify-between gap-4 border-b border-[#333338] bg-[#232327]/60 px-3 py-2 text-[13px] last:border-b-0"
            >
              <span className="shrink-0 text-[#a1a1aa]">{r.label}</span>
              <span className={`min-w-0 truncate text-right font-medium text-[#e4e4e7] ${r.mono ? 'font-mono text-[12px]' : ''}`}>
                {r.value}
              </span>
            </div>
          ))}
        </div>
        <p className="text-[11px] leading-relaxed text-[#6f6f78]">
          版本号由后端 /api/meta 统一提供；点击「检查更新」从配置的更新源（UPDATE_URL）查询最新版本，发现新版本时请到发布渠道获取安装包。
        </p>
      </div>
    </Modal>
  )
}
