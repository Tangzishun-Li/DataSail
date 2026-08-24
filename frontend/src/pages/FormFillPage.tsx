// Run65-P3-6：多页表单填写页（section 分页 + 进度条 + 前进/后退导航）
// 路由：/form/:token → FormFillPage
// API：GET /form/{token} → 表单定义 | POST /form/{token}/responses → 提交回复
// 渲染逻辑已提取到共享组件 FormPreview
// P7-3：支持 ?embed=1 查询参数——隐藏品牌导航条/页脚，仅保留表单内容，
//       并通过 postMessage 向父窗口发送高度变化 + 提交结果通知（iframe/SDK 嵌入用）
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { getApiBase } from '../api/client'
import { formCaptchaApi } from '../api/client'
import * as offlineQueue from '../lib/offlineQueue'
import { toast } from '../lib/toast'
import FormPreview, { validate, splitIntoPages, evaluateConditions, detectLocale, type FormDefinition } from '../components/FormPreview'
import { useSwipeNavigation } from '../lib/useSwipeNavigation'

/** P7-3: 嵌入模式下向父窗口发消息（非嵌入/无父窗口时静默失败） */
function postToParent(payload: Record<string, unknown>) {
  try {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage(payload, '*')
    }
  } catch { /* 跨域不可达时忽略 */ }
}

/* ── P8-1: PWA（manifest 注入 + Service Worker 注册，失败静默降级） ── */

/** 移动端或已以 standalone 模式运行时视为 PWA 候选环境 */
function isPwaCandidate(): boolean {
  try {
    const standalone =
      window.matchMedia?.('(display-mode: standalone)').matches ||
      (navigator as unknown as { standalone?: boolean }).standalone === true
    const mobile = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)
    return Boolean(standalone || mobile)
  } catch {
    return false
  }
}

/** 按平台给出「添加到主屏幕」引导文案（纯文案，不引依赖） */
function pwaInstallHint(): string {
  const ua = navigator.userAgent
  if (/iPhone|iPad|iPod/i.test(ua)) {
    return '在 Safari 中点「分享」→「添加到主屏幕」，即可把此表单安装到手机桌面。'
  }
  if (/Android/i.test(ua)) {
    return '在浏览器菜单中选择「添加到主屏幕」或「安装应用」，即可把此表单安装到手机桌面。'
  }
  return '在浏览器菜单中选择「添加到主屏幕」，即可把此表单安装到设备桌面。'
}

/** 注入 <link rel="manifest"> 并注册表单专属 Service Worker；任何失败均静默降级 */
function setupFormPwa(token: string) {
  try {
    const base = getApiBase()
    const suffix = `/${encodeURIComponent(token)}`
    if (isPwaCandidate() && !document.querySelector('link[rel="manifest"]')) {
      const link = document.createElement('link')
      link.rel = 'manifest'
      link.href = `${base}/form${suffix}/manifest.webmanifest`
      document.head.appendChild(link)
    }
    if ('serviceWorker' in navigator) {
      // sw.js 按表单动态生成，作用域即 /form/{token}/，天然隔离其他页面
      navigator.serviceWorker.register(`${base}/form${suffix}/sw.js`).catch(() => { /* 静默降级 */ })
    }
  } catch { /* 静默降级 */ }
}

/* ── P8-2: 网络类失败判定（离线入队条件） ── */

/** fetch 层异常 = 断网/DNS/超时/连接被拒 → 可离线入队重试 */
function isOfflineError(err: unknown): boolean {
  return err instanceof TypeError || (err instanceof Error && err.name === 'AbortError')
}

/**
 * HTTP 层网络类失败：5xx 服务端/网关不可用、0 无响应。
 * 4xx（校验失败/表单关闭/限频）不属网络故障，不入队——重放也不会成功。
 */
function isNetworkClassFailure(status: number): boolean {
  return status === 0 || status >= 500
}

/* ── Logo（品牌一致性） ── */
function Logo() {
  return (
    <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[var(--accent)] to-[var(--accent-dim)] shadow-[0_0_0_1px_rgba(59,130,246,0.35),0_2px_8px_rgba(59,130,246,0.25)]">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
        <path d="M3 17 L9 7 L14 13 L21 4" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M3 21 L21 21" stroke="#fff" strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      </svg>
    </span>
  )
}

/* ── Spinner ── */

function Spinner() {
  return (
    <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
  )
}

/* ── 主组件 ── */

export default function FormFillPage() {
  const { token } = useParams<{ token: string }>()

  const [formDef, setFormDef] = useState<FormDefinition | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [answers, setAnswers] = useState<Record<string, any>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [submitting, setSubmitting] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [submitError, setSubmitError] = useState('')
  const [currentPage, setCurrentPage] = useState(0)
  const [locale, setLocale] = useState('zh')

  // P6-3: 验证码状态
  const [captchaId, setCaptchaId] = useState('')
  const [captchaImage, setCaptchaImage] = useState('')
  const [captchaAnswer, setCaptchaAnswer] = useState('')

  // P7-3: ?embed=1 嵌入模式——隐藏品牌导航条，仅保留表单内容
  const [embedMode, setEmbedMode] = useState(false)

  // P8-2: 离线提交队列——待同步数量 / 本页提交是否已离线入队 / 同步进行中
  const [pendingCount, setPendingCount] = useState(() => offlineQueue.count())
  const [queued, setQueued] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const syncRunningRef = useRef(false)

  // P8-1: PWA——移动端/standalone 时注入 manifest 并注册 Service Worker（失败静默降级）
  useEffect(() => {
    if (token) setupFormPwa(token)
  }, [token])

  // P8-2: 待同步数量刷新（本页入队/清除后调用）
  const refreshPending = useCallback(() => setPendingCount(offlineQueue.count()), [])

  // P8-2: 重放离线队列——按入队顺序逐条提交；成功→toast「离线提交已同步」+清除条目；
  // 仍失败（4xx 校验 / 429 限频 / 5xx）→保留条目下次再试；网络仍不可达→本轮终止
  const syncPending = useCallback(async () => {
    if (syncRunningRef.current || !navigator.onLine) return
    syncRunningRef.current = true
    setSyncing(true)
    try {
      for (const item of offlineQueue.list()) {
        try {
          const res = await fetch(`${getApiBase()}/form/${item.token}/responses`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Idempotency-Key': item.nonce },
            body: JSON.stringify({ answers: item.answers, ...(item.files ? { files: item.files } : {}) }),
          })
          if (res.ok) {
            offlineQueue.remove(item.nonce)
            toast.success('离线提交已同步')
          }
        } catch {
          break // 网络仍不可达：停止本轮，等下次 online 事件
        }
      }
    } finally {
      syncRunningRef.current = false
      setSyncing(false)
      const left = offlineQueue.count()
      setPendingCount(left)
      if (left === 0) setQueued(false) // 全部同步完成：撤掉黄条回到正常填写视图
    }
  }, [])

  // P8-2: 恢复网络（window online）自动重放；storage 事件跟随其他标签页的队列变化
  useEffect(() => {
    refreshPending()
    const onOnline = () => { void syncPending() }
    const onStorage = () => refreshPending()
    window.addEventListener('online', onOnline)
    window.addEventListener('storage', onStorage)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('storage', onStorage)
    }
  }, [refreshPending, syncPending])

  // P8-5: 多页表单总页数（镜像 FormPreview 的分页规则：手动隐藏 + 条件逻辑 + section 拆分）
  const totalPages = useMemo(() => {
    if (!formDef) return 1
    const visible = (formDef.fields ?? []).filter((f) => f.visible !== false && evaluateConditions(f, answers))
    return Math.max(splitIntoPages(visible).length, 1)
  }, [formDef, answers])

  // P8-5: 滑动翻页手势（仅多页启用；单页表单 hook 内部直接禁用）
  const { swipeHandlers, swipe } = useSwipeNavigation({
    currentPage,
    totalPages,
    onPageChange: setCurrentPage,
  })
  // 跟手位移：拖动中实时跟随（无过渡），松手/翻页后归零并带过渡动画回弹
  const swipeStyle = swipe.swiping
    ? { transform: `translateX(${swipe.offsetX}px)`, transition: 'none' }
    : { transform: 'translateX(0px)', transition: 'transform 200ms ease-out' }

  // P7-3: 嵌入模式下内容高度变化时通知父窗口（iframe 高度自适应）
  useEffect(() => {
    if (!embedMode) return
    let lastHeight = 0
    const notify = () => {
      const h = Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)
      if (h !== lastHeight) {
        lastHeight = h
        postToParent({ type: 'ds-embed-height', height: h })
      }
    }
    notify()
    const observer = new ResizeObserver(notify)
    observer.observe(document.body)
    return () => observer.disconnect()
  }, [embedMode, formDef, currentPage, submitted, error, loading])

  // P4-6: 从 URL 参数检测 locale
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const urlLang = params.get('lang')
    if (urlLang) setLocale(urlLang)
    if (params.get('embed')) setEmbedMode(true)
  }, [])

  // P4-6: 表单加载后根据 supported_languages 自动检测 locale
  useEffect(() => {
    if (!formDef?.supported_languages?.length) return
    const detected = detectLocale(formDef.supported_languages, formDef.default_language || 'zh')
    const params = new URLSearchParams(window.location.search)
    const urlLang = params.get('lang')
    if (!urlLang) setLocale(detected)
  }, [formDef])

  // P4-6: 切换语言时更新 URL 参数
  const handleLocaleChange = useCallback((lang: string) => {
    setLocale(lang)
    const url = new URL(window.location.href)
    url.searchParams.set('lang', lang)
    window.history.replaceState({}, '', url.toString())
  }, [])

  // 加载表单定义
  useEffect(() => {
    if (!token) return
    let cancelled = false
    const load = async () => {
      setLoading(true)
      setError('')
      try {
        const langParam = locale ? `?lang=${locale}` : ''
        const res = await fetch(`${getApiBase()}/form/${token}${langParam}`)
        if (!res.ok) {
          if (res.status === 410) throw new Error('此表单已关闭或已过期')
          if (res.status === 404) throw new Error('表单链接无效或已过期')
          throw new Error(res.statusText)
        }
        const data = await res.json()
        if (!cancelled) {
          setFormDef(data)
          // 初始化答案
          const init: Record<string, any> = {}
          for (const f of data.fields ?? []) {
            if (f.type === 'multiselect' || f.type === 'checkbox' || f.type === 'file') init[f.id] = []
            else if (f.type === 'rating') init[f.id] = 0
            else init[f.id] = ''
          }
          setAnswers(init)
        }
      } catch (err: any) {
        if (!cancelled) setError(err.message || '加载失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    load()
    return () => { cancelled = true }
  }, [token, locale])

  // P6-3: 加载验证码
  const loadCaptcha = useCallback(async () => {
    if (!token) return
    try {
      const res = await formCaptchaApi.getCaptcha(token)
      setCaptchaId(res.captcha_id)
      setCaptchaImage(res.image)
      setCaptchaAnswer('')
    } catch {
      // 验证码加载失败静默处理
    }
  }, [token])

  // P6-3: 表单加载后如果需要验证码则自动加载
  useEffect(() => {
    if ((formDef as any)?.require_captcha) {
      loadCaptcha()
    }
  }, [formDef, loadCaptcha])

  const updateAnswer = useCallback((fieldId: string, value: any) => {
    setAnswers((prev) => ({ ...prev, [fieldId]: value }))
    setErrors((prev) => {
      if (prev[fieldId]) {
        const next = { ...prev }
        delete next[fieldId]
        return next
      }
      return prev
    })
  }, [])

  // P8-4: 上传单个文件到 /form/{token}/upload，返回 file_id
  const uploadOneFile = useCallback(async (fieldId: string, blob: Blob, filename: string): Promise<number> => {
    const fd = new FormData()
    // 压缩产物是 JPEG blob（无文件名），统一按 .jpg 命名；原文件保留原名
    const uploadName = blob instanceof File ? blob.name : filename.replace(/\.[^.]*$/, '') + '.jpg'
    fd.append('file', blob, uploadName)
    fd.append('field_id', fieldId)
    const res = await fetch(`${getApiBase()}/form/${token}/upload`, { method: 'POST', body: fd })
    if (!res.ok) {
      let detail = res.statusText
      try {
        const j = await res.json()
        detail = typeof j.detail === 'string' ? j.detail : detail
      } catch { /* ignore */ }
      throw new Error(`文件上传失败：${detail}`)
    }
    const data = await res.json()
    return data.file_id
  }, [token])

  const handleSubmit = useCallback(async () => {
    if (!formDef || !token) return
    // 校验所有页
    const allFields = (formDef.fields ?? []).filter(f => f.visible !== false && f.type !== 'section')
    const errs = validate(allFields, answers)
    setErrors(errs)
    if (Object.keys(errs).length > 0) {
      // 找到第一个错误所在的页
      const visibleAll = (formDef.fields ?? []).filter(f => f.visible !== false)
      const pages = splitIntoPages(visibleAll)
      const firstErrField = allFields.find(f => errs[f.id])
      if (firstErrField) {
        for (let i = 0; i < pages.length; i++) {
          if (pages[i].fields.some((f) => f.id === firstErrField.id)) {
            setCurrentPage(i)
            break
          }
        }
      }
      const firstErrId = Object.keys(errs)[0]
      const el = document.getElementById(`field-${firstErrId}`)
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      return
    }

    setSubmitting(true)
    setSubmitError('')
    // 只提交可见字段的答案（P8-2: 提到 try 外，离线入队与在线提交共用同一份）
    const visibleIds = new Set(
      (formDef.fields ?? [])
        .filter((f) => f.visible !== false && evaluateConditions(f, answers))
        .map((f) => f.id)
    )
    const visibleAnswers: Record<string, any> = {}
    for (const [k, v] of Object.entries(answers)) {
      if (visibleIds.has(k)) visibleAnswers[k] = v
    }
    // P8-2: 幂等键——每次点击提交生成新 nonce，网络失败入队后重放复用同一 nonce
    const nonce = offlineQueue.makeNonce()
    // P8-4×P8-2 集成：file 引用提到 try 外，离线入队路径也能携带（重放不丢附件）
    const fileRefs: Record<string, number[]> = {}
    // 入队前把可能残留的 Blob 值替换为文件名摘要（Blob 进 JSON.stringify 会变成 {}）
    const queueSubmission = () => {
      const safeAnswers: Record<string, any> = {}
      for (const [k, v] of Object.entries(visibleAnswers)) {
        if (Array.isArray(v) && v.some((p) => p && typeof p === 'object' && 'blob' in p)) {
          safeAnswers[k] = v.map((p: any) => p?.file?.name ?? '附件')
        } else {
          safeAnswers[k] = v
        }
      }
      offlineQueue.add({
        token,
        answers: safeAnswers,
        ...(Object.keys(fileRefs).length > 0 ? { files: fileRefs } : {}),
        created_at: Date.now(),
        nonce,
      })
    }
    try {
      // P8-4: file 字段值是 PickedFile[]（含 Blob），不能直接 JSON 序列化——
      // 先逐个上传拿 file_id，再以 {field_id: [file_id]} 形式随提交引用
      for (const f of formDef.fields ?? []) {
        if (f.type !== 'file' || !visibleIds.has(f.id)) continue
        const picked = (answers[f.id] ?? []) as Array<{ blob: Blob; file: File }>
        if (picked.length === 0) continue
        const ids: number[] = []
        for (const p of picked) {
          ids.push(await uploadOneFile(f.id, p.blob, p.file.name))
        }
        fileRefs[f.id] = ids
        // answers 里只留文件名摘要，避免 Blob 进入 JSON 序列化
        delete visibleAnswers[f.id]
      }
      const res = await fetch(`${getApiBase()}/form/${token}/responses`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Idempotency-Key': nonce, // P8-2: 离线重放幂等
        },
        body: JSON.stringify({
          answers: visibleAnswers,
          ...(Object.keys(fileRefs).length > 0 ? { files: fileRefs } : {}),
          // P6-3: 验证码
          ...((formDef as any)?.require_captcha ? { captcha_id: captchaId, captcha_answer: captchaAnswer } : {}),
        }),
      })
      if (!res.ok) {
        let detail = res.statusText
        try {
          const j = await res.json()
          detail = typeof j.detail === 'string' ? j.detail : (j.detail?.errors?.join('；') || j.message || detail)
        } catch { /* ignore */ }
        // P8-2: 网络类失败（超时/断网/网关 5xx）→ 先落地离线队列再提示
        if (isNetworkClassFailure(res.status)) {
          queueSubmission()
          setQueued(true)
          postToParent({ type: 'ds-form-error', message: '网络异常，提交已保存待同步' })
          return
        }
        if (res.status === 410) throw new Error('此表单已关闭')
        if (res.status === 429) throw new Error('提交过于频繁，请稍后再试')
        throw new Error(detail)
      }
      setSubmitted(true)
      // P7-3: 通知父窗口提交成功（SDK onComplete 回调）
      postToParent({ type: 'ds-form-submitted', response_id: null })
    } catch (err: any) {
      // P8-2: fetch 层异常（TypeError=断网/DNS/超时）→ 离线入队，数据不丢
      if (isOfflineError(err)) {
        queueSubmission()
        setQueued(true)
        postToParent({ type: 'ds-form-error', message: '网络异常，提交已保存待同步' })
        return
      }
      setSubmitError(err.message || '提交失败，请稍后重试')
      // P7-3: 通知父窗口提交失败（SDK onError 回调）
      postToParent({ type: 'ds-form-error', message: err.message || '提交失败，请稍后重试' })
    } finally {
      setSubmitting(false)
    }
  }, [formDef, token, answers, captchaId, captchaAnswer, uploadOneFile])

  /* ── 渲染 ── */

  // 加载中
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="flex flex-col items-center gap-3">
          <Spinner />
          <span className="text-[13px] text-[var(--text-3)]">加载表单中…</span>
        </div>
      </div>
    )
  }

  // 加载失败
  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="mx-4 w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-8 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-[var(--danger-soft)]">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden>
              <circle cx="12" cy="12" r="10" stroke="var(--danger)" strokeWidth="2" />
              <path d="M15 9l-6 6M9 9l6 6" stroke="var(--danger)" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </div>
          <h2 className="mb-2 text-[16px] font-semibold text-[var(--text)]">无法加载表单</h2>
          <p className="text-[13px] text-[var(--text-3)]">{error}</p>
        </div>
      </div>
    )
  }

  // 提交成功
  if (submitted) {
    const successMsg = formDef?.layout?.success_message || '感谢您的填写！'
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="mx-4 w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-8 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-[var(--ok-soft)]">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden>
              <circle cx="12" cy="12" r="10" stroke="var(--ok)" strokeWidth="2" />
              <path d="M8 12.5l2.5 2.5L16 9.5" stroke="var(--ok)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <h2 className="mb-2 text-[16px] font-semibold text-[var(--text)]">提交成功</h2>
          <p className="text-[13px] text-[var(--text-3)]">{successMsg}</p>
          {/* P8-1: 「添加到主屏幕」引导（纯文案，不引依赖；仅移动端候选环境展示） */}
          {isPwaCandidate() && (
            <p className="mt-4 rounded-lg border border-[var(--border)] bg-[var(--bg0)] px-3 py-2 text-[12px] leading-relaxed text-[var(--text-3)]">
              📱 {pwaInstallHint()}
            </p>
          )}
        </div>
      </div>
    )
  }

  // 正常表单 — FormPreview 负责全部渲染（字段、条件、分页、导航、提交按钮）
  // P7-3: embed 模式隐藏品牌导航条，仅保留表单内容（透明背景适配宿主页面）
  // P8-2: queued=true 时顶部黄条提示「已保存待同步」（覆盖 loading/error/submitted 之外的正常渲染路径）
  if (queued) {
    return (
      <div className="flex min-h-screen flex-col bg-[var(--bg0)]">
        <div className="flex items-start gap-2 border-b border-[#b45309]/30 bg-[#fbbf24]/15 px-4 py-3 text-[13px] text-[#fcd34d]">
          <span aria-hidden>⚠️</span>
          <span>
            网络异常，提交已保存在本机（{pendingCount} 条离线提交待同步）。恢复网络后将自动上传，无需重新填写。
          </span>
          <button
            type="button"
            onClick={() => { void syncPending() }}
            disabled={syncing || !navigator.onLine}
            className="ml-auto shrink-0 rounded-md border border-[#b45309]/40 px-2 py-0.5 text-[12px] text-[#fcd34d] hover:bg-[#fbbf24]/20 disabled:opacity-50"
          >
            {syncing ? '同步中…' : '立即重试'}
          </button>
        </div>
        <main className="flex flex-1 justify-center px-4 py-8 sm:px-6">
          <div className="w-full max-w-2xl max-md:max-w-[480px]" {...swipeHandlers}>
            <div style={swipeStyle}>
              <FormPreview
                definition={formDef!}
                answers={answers}
                onAnswerChange={updateAnswer}
                errors={errors}
                currentPage={currentPage}
                onPageChange={setCurrentPage}
                onSubmit={handleSubmit}
                submitting={submitting}
                submitText={formDef?.layout?.submit_text || '提交'}
                submitError={submitError}
                locale={locale}
                onLocaleChange={handleLocaleChange}
              />
            </div>
          </div>
        </main>
      </div>
    )
  }

  const embedView = (
    <div className="min-h-screen bg-transparent">
      <main className="flex justify-center px-2 py-4">
        <div className="w-full max-w-2xl">
          <FormPreview
            definition={formDef!}
            answers={answers}
            onAnswerChange={updateAnswer}
            errors={errors}
            currentPage={currentPage}
            onPageChange={setCurrentPage}
            onSubmit={handleSubmit}
            submitting={submitting}
            submitText={formDef?.layout?.submit_text || '提交'}
            submitError={submitError}
            locale={locale}
            onLocaleChange={handleLocaleChange}
          />
        </div>
      </main>
    </div>
  )
  if (embedMode) return embedView

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg0)]">
      {/* 顶部品牌条 */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--bg1)]/90 px-4 backdrop-blur">
        <Logo />
        <span className="text-[14px] font-bold tracking-wide text-[var(--text)]">
          DataSail <span className="font-normal text-[var(--text-3)]">数帆</span>
        </span>
      </header>

      {/* 表单主体 */}
      <main className="flex flex-1 justify-center px-4 py-8 sm:px-6 max-md:px-3 max-md:py-4">
        <div className="w-full max-w-2xl max-md:max-w-[480px]" {...swipeHandlers}>
          <div style={swipeStyle}>
            <FormPreview
              definition={formDef!}
              answers={answers}
              onAnswerChange={updateAnswer}
              errors={errors}
              currentPage={currentPage}
              onPageChange={setCurrentPage}
              onSubmit={handleSubmit}
              submitting={submitting}
              submitText={formDef?.layout?.submit_text || '提交'}
              submitError={submitError}
              locale={locale}
              onLocaleChange={handleLocaleChange}
            />
          </div>

          {/* P6-3: 验证码区域 */}
          {(formDef as any)?.require_captcha && !submitted && (
            <div className="mt-4 flex flex-col gap-3 rounded-xl border border-[var(--border)] bg-[var(--bg1)] p-4">
              <div className="text-[12px] font-medium text-[var(--text)]">验证码</div>
              <div className="flex items-center gap-3">
                {captchaImage && (
                  <img
                    src={captchaImage}
                    alt="验证码"
                    className="h-10 w-28 rounded border border-[var(--border)] object-cover"
                  />
                )}
                <button
                  type="button"
                  onClick={loadCaptcha}
                  className="text-[11px] text-[var(--accent)] hover:underline"
                >
                  换一张
                </button>
              </div>
              <input
                type="text"
                value={captchaAnswer}
                onChange={(e) => setCaptchaAnswer(e.target.value)}
                className="input h-8 w-full max-w-[200px] text-[12px] max-md:h-11 max-md:max-w-none max-md:text-[16px]"
                placeholder="请输入验证码"
                autoComplete="off"
              />
            </div>
          )}
        </div>
      </main>
    </div>
  )
}
