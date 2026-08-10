// 关于弹窗（O1+J2）：产品名 / 当前版本（后端 /api/meta 单一来源，失败显示「未知」）/
// 前端构建版本（vite define 注入的 __APP_VERSION__，编译期来自 package.json）/
// 后端地址 /「检查更新」按钮（调 /api/meta/updates）。
// J2：发现新版本 → 弹窗展示（新版本号 / 当前版本 / 更新说明摘要 / 下载按钮）；
// 桌面端（Tauri）点「前往下载」用 shell open 打开系统浏览器，Web 端降级 window.open / 复制链接；
// 无新版本 / 未配置更新源时行为与原先一致（Toast）。
import { useCallback, useEffect, useState } from 'react'
import { ApiError, getApiBase, metaApi } from '../api/client'
import type { AppMeta, UpdateInfo } from '../api/client'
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
  // 发现新版本后挂起的更新信息（非空即显示「发现新版本」弹窗，叠加在关于弹窗之上）
  const [updateInfo, setUpdateInfo] = useState<UpdateInfo | null>(null)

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
        // 有新版本 → 弹窗（新版本号 / 当前版本 / 更新说明 / 下载按钮）
        setUpdateInfo(info)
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

  /** 打开下载链接：Tauri 桌面端走 shell open（系统浏览器），Web 端 window.open，被拦截则复制链接。
   *  Tauri v2 的 __TAURI__.shell 命名空间需前端引入 @tauri-apps/plugin-shell 才存在；本仓库桌面端
   *  仅依赖 withGlobalTauri 注入的 core，故核心路径用 core.invoke 直调插件命令 plugin:shell|open
   * （Rust 侧已注册 tauri-plugin-shell + capabilities 授予 shell:allow-open）。 */
  const openDownload = async (url: string) => {
    const tauri = (
      window as unknown as {
        __TAURI__?: {
          shell?: { open?: (u: string) => Promise<void> }
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__
    if (tauri?.shell?.open) {
      try {
        await tauri.shell.open(url)
        return
      } catch {
        /* 桌面端 shell.open 失败：继续走 invoke 直调 */
      }
    }
    if (tauri?.core?.invoke) {
      try {
        await tauri.core.invoke('plugin:shell|open', { path: url })
        return
      } catch {
        /* 桌面端 invoke 失败（权限未授予等）：降级 window.open */
      }
    }
    const win = window.open(url, '_blank', 'noopener')
    if (!win) {
      try {
        await navigator.clipboard.writeText(url)
        toast.info('已复制下载链接，请粘贴到浏览器打开')
      } catch {
        toast.error(`无法打开下载链接，请手动复制：${url}`)
      }
    }
  }

  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: '产品名', value: metaFailed ? '未知' : meta?.name || '未知' },
    { label: '当前版本', value: metaFailed ? '未知' : meta?.version || '未知', mono: true },
    { label: '前端构建版本', value: __APP_VERSION__, mono: true },
    { label: '后端地址', value: getApiBase() || '同源（当前页面）', mono: true },
  ]

  const updateNotes = updateInfo?.release_notes || updateInfo?.notes

  return (
    <Modal
      title="关于 DataSail 数帆"
      width={460}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="btn-dialog">
            关闭
          </button>
          <button
            onClick={checkUpdates}
            disabled={checking}
            className="btn-dialog btn-dialog-primary"
          >
            {checking ? '检查中…' : '检查更新'}
          </button>
        </>
      }
    >
      <div className="space-y-2.5">
        <div className="overflow-hidden rounded-lg border border-[var(--border)]">
          {rows.map((r) => (
            <div
              key={r.label}
              className="flex items-center justify-between gap-4 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)] px-3 py-2 text-[13px] last:border-b-0"
            >
              <span className="shrink-0 text-[var(--text-2)]">{r.label}</span>
              <span className={`min-w-0 truncate text-right font-medium text-[var(--text)] ${r.mono ? 'font-mono text-[12px]' : ''}`}>
                {r.value}
              </span>
            </div>
          ))}
        </div>
        <p className="text-[11px] leading-relaxed text-[var(--text-3)]">
          版本号由后端 /api/meta 统一提供；点击「检查更新」从配置的更新源（UPDATE_URL）查询最新版本，发现新版本时弹窗展示更新说明并可一键前往下载。
        </p>
      </div>

      {/* J2 发现新版本弹窗：叠加在关于弹窗之上（stopKeyPropagation 保证 Escape 只关本层） */}
      {updateInfo && (
        <Modal
          title="发现新版本"
          width={460}
          onClose={() => setUpdateInfo(null)}
          stopKeyPropagation
          footer={
            <>
              <button onClick={() => setUpdateInfo(null)} className="btn-dialog">
                稍后再说
              </button>
              {updateInfo.download_url ? (
                <button
                  onClick={() => openDownload(updateInfo.download_url!)}
                  className="btn-dialog btn-dialog-primary"
                >
                  前往下载
                </button>
              ) : (
                <span className="self-center text-[11px] text-[var(--text-3)]">
                  发布渠道暂未提供下载链接
                </span>
              )}
            </>
          }
        >
          <div className="space-y-2.5">
            <div className="overflow-hidden rounded-lg border border-[var(--border)]">
              <div className="flex items-center justify-between gap-4 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)] px-3 py-2 text-[13px]">
                <span className="shrink-0 text-[var(--text-2)]">新版本号</span>
                <span className="min-w-0 truncate text-right font-mono text-[12px] font-medium text-[var(--text)]">
                  {updateInfo.latest_version}
                </span>
              </div>
              <div className="flex items-center justify-between gap-4 px-3 py-2 text-[13px]">
                <span className="shrink-0 text-[var(--text-2)]">当前版本</span>
                <span className="min-w-0 truncate text-right font-mono text-[12px] font-medium text-[var(--text)]">
                  {meta?.version || '未知'}
                </span>
              </div>
            </div>
            {updateNotes && (
              <div className="rounded-lg border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)] px-3 py-2">
                <div className="mb-1 text-[12px] font-medium text-[var(--text-2)]">更新说明</div>
                <div className="max-h-[180px] overflow-y-auto whitespace-pre-wrap text-[12px] leading-relaxed text-[var(--text)]">
                  {updateNotes}
                </div>
              </div>
            )}
          </div>
        </Modal>
      )}
    </Modal>
  )
}
