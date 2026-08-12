// 关于弹窗（O1+J2）：产品名 / 当前版本（后端 /api/meta 单一来源，失败显示「未知」）/
// 前端构建版本（vite define 注入的 __APP_VERSION__，编译期来自 package.json）/
// 后端地址 /「检查更新」按钮（调 /api/meta/updates）。
// J2：发现新版本 → 弹窗展示（新版本号 / 当前版本 / 更新说明摘要 / 下载按钮）；
// 桌面端（Tauri）点「前往下载」用 shell open 打开系统浏览器，Web 端降级 window.open / 复制链接；
// 无新版本 / 未配置更新源时行为与原先一致（Toast）。
import { useCallback, useEffect, useState } from 'react'
import { ApiError, getApiBase, getAutostart, isTauri, metaApi, setApiBase, setAutostart } from '../api/client'
import type { AppMeta, UpdateInfo } from '../api/client'
import { toast } from '../lib/toast'
import { Modal, Toggle } from './ui'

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

  /* ---------- Run34-B 后端地址设置（桌面端专属，Web 端隐藏） ---------- */
  const isDesktop = isTauri()
  const [baseInput, setBaseInput] = useState(() => getApiBase() || '')
  const [savingBase, setSavingBase] = useState(false)
  const [testing, setTesting] = useState(false)
  /** 连接测试结果：null=未测试；ok=true 绿色成功；ok=false 红色失败+详情 */
  const [testResult, setTestResult] = useState<{ ok: boolean; msg: string } | null>(null)
  /** 最近一次「测试连接」用的地址（保存时若测试失败且地址未变，再确认一次） */
  const [testedBase, setTestedBase] = useState('')
  /** 保存成功后的提示（重启生效），与测试状态区分 */
  const [savedHint, setSavedHint] = useState(false)

  /* ---------- Run39-D 开机自启开关（桌面端专属，Web 端隐藏） ---------- */
  /** 开机自启状态：null = 加载中/未知（开关禁用）；true/false = 当前生效状态 */
  const [autoEnabled, setAutoEnabled] = useState<boolean | null>(null)
  /** 状态读取失败（开关禁用，重新打开弹窗可重试） */
  const [autoLoadFailed, setAutoLoadFailed] = useState(false)

  const loadAutostart = useCallback(async () => {
    if (!isDesktop) return
    try {
      const v = await getAutostart()
      setAutoEnabled(v)
      setAutoLoadFailed(false)
    } catch (err) {
      setAutoEnabled(null)
      setAutoLoadFailed(true)
      toast.error(err instanceof ApiError ? err.message : '读取开机自启状态失败')
    }
  }, [isDesktop])

  useEffect(() => {
    loadAutostart()
  }, [loadAutostart])

  /** 切换开机自启：乐观更新 → invoke 写盘 → 以回读的真实状态对齐开关；失败回滚 + toast */
  const toggleAutostart = async (target: boolean) => {
    const prev = autoEnabled
    setAutoEnabled(target)
    try {
      const v = await setAutostart(target)
      if (v === null) throw new Error('当前为 Web 环境，无法设置开机自启')
      setAutoEnabled(v)
      toast.success(v ? '已开启开机自启' : '已关闭开机自启')
    } catch (err) {
      setAutoEnabled(prev)
      toast.error(err instanceof ApiError ? err.message : '切换开机自启失败')
    }
  }

  /** 与 Rust 侧 normalize_api_base 对齐的前端校验（即时反馈，不依赖 invoke） */
  const normalizeBase = (raw: string): { ok: true; value: string } | { ok: false; msg: string } => {
    const trimmed = raw.trim().replace(/\/+$/, '')
    if (!trimmed) return { ok: false, msg: '请输入后端地址' }
    if (!/^https?:\/\//i.test(trimmed)) return { ok: false, msg: '地址必须以 http:// 或 https:// 开头' }
    return { ok: true, value: trimmed }
  }

  /** 测试连接：fetch {新地址}/api/health，3s 超时，成功/失败均给出清晰状态 */
  const testConnection = async () => {
    const n = normalizeBase(baseInput)
    if (!n.ok) {
      setTestResult({ ok: false, msg: n.msg })
      return
    }
    setTesting(true)
    setTestResult(null)
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 3000)
    try {
      const res = await fetch(`${n.value}/api/health`, { signal: controller.signal })
      if (res.ok) {
        setTestResult({ ok: true, msg: '连接成功：后端服务正常响应' })
      } else {
        setTestResult({ ok: false, msg: `连接失败：服务返回 HTTP ${res.status}${res.statusText ? `（${res.statusText}）` : ''}` })
      }
    } catch {
      // abort = 3s 超时；其余为 DNS/拒绝连接/CORS 等网络层失败
      setTestResult({
        ok: false,
        msg: controller.signal.aborted
          ? '连接超时（3 秒无响应）：请检查地址、端口与网络可达性'
          : '连接失败：无法访问该地址（网络错误或被浏览器跨域拦截）',
      })
    } finally {
      clearTimeout(timer)
      setTesting(false)
    }
    setTestedBase(n.value)
  }

  const saveBase = async () => {
    const n = normalizeBase(baseInput)
    if (!n.ok) {
      setTestResult({ ok: false, msg: n.msg })
      return
    }
    // 已测得连不上且输入未变：二次确认，避免误存死地址
    if (testResult && !testResult.ok && testedBase === n.value && !window.confirm('当前地址连接测试未通过，仍要保存吗？')) {
      return
    }
    setSavingBase(true)
    try {
      const ok = await setApiBase(n.value)
      if (!ok) {
        toast.error('当前为 Web 环境，无法保存后端地址')
        return
      }
      setBaseInput(n.value)
      setSavedHint(true)
      setTestResult(null)
      toast.success('后端地址已保存，重启应用后生效')
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : '保存后端地址失败')
    } finally {
      setSavingBase(false)
    }
  }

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
        {/* Run34-B 后端地址设置（桌面端专属，Web 端隐藏；连通测试失败给红色状态+详情） */}
        {isDesktop && (
          <div
            data-testid="run34b-backend-addr-card"
            className="rounded-lg border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)] p-3"
          >
            <div className="mb-1 text-[12px] font-medium text-[var(--text)]">后端地址设置</div>
            <div className="mb-2 text-[11px] leading-relaxed text-[var(--text-3)]">
              当前生效：<span className="font-mono text-[var(--text-2)]">{getApiBase() || '同源（当前页面）'}</span>
              <br />
              保存后写入本机配置文件，<b className="text-[var(--text-2)]">重启应用后生效</b>（当前会话仍使用原地址）
            </div>
            <input
              data-testid="run34b-backend-addr-input"
              className="input w-full font-mono text-[12px]"
              value={baseInput}
              onChange={(e) => {
                setBaseInput(e.target.value)
                setTestResult(null)
              }}
              placeholder="http://127.0.0.1:8000"
              spellCheck={false}
              autoComplete="off"
            />
            <div className="mt-2 flex items-center gap-2">
              <button
                type="button"
                data-testid="run34b-test-btn"
                className="btn"
                onClick={testConnection}
                disabled={testing}
              >
                {testing ? '测试中…' : '测试连接'}
              </button>
              <button
                type="button"
                data-testid="run34b-save-btn"
                className="btn btn-primary"
                onClick={saveBase}
                disabled={savingBase}
              >
                {savingBase ? '保存中…' : '保存'}
              </button>
              {savedHint && (
                <span className="text-[11px] text-[var(--text-3)]">已保存，重启应用后生效</span>
              )}
            </div>
            {testResult && (
              <div
                data-testid="run34b-test-status"
                role="status"
                className={`mt-2 rounded border px-2.5 py-1.5 text-[11px] leading-relaxed ${
                  testResult.ok
                    ? 'border-[var(--ok-soft)] bg-[color-mix(in_srgb,var(--ok-soft)_35%,transparent)] text-[var(--text-ok)]'
                    : 'border-red-500/30 bg-red-500/10 text-red-500'
                }`}
              >
                {testResult.ok ? '✓ ' : '✗ '}
                {testResult.msg}
              </div>
            )}
          </div>
        )}
        {/* Run39-D 开机自启开关（桌面端专属，Web 端隐藏；状态读取中禁用开关，切换失败 toast + 回滚） */}
        {isDesktop && (
          <div
            data-testid="run39d-autostart-card"
            className="rounded-lg border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_60%,transparent)] p-3"
          >
            <div className="flex items-center justify-between gap-3">
              <div>
                <div className="mb-1 text-[12px] font-medium text-[var(--text)]">开机自启</div>
                <div className="text-[11px] leading-relaxed text-[var(--text-3)]">
                  {autoLoadFailed
                    ? '读取状态失败，开关已禁用（重新打开弹窗可重试）'
                    : autoEnabled === null
                      ? '正在读取当前状态…'
                      : autoEnabled
                        ? '登录系统后自动启动 DataSail（macOS 登录项 / Windows 注册表）'
                        : '当前未启用开机自启'}
                </div>
              </div>
              <div data-testid="run39d-autostart-toggle">
                <Toggle
                  checked={autoEnabled === true}
                  disabled={autoEnabled === null}
                  onChange={toggleAutostart}
                  title="开机自启"
                />
              </div>
            </div>
          </div>
        )}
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
