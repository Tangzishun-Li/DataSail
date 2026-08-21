// P8-3 新回复浏览器通知：门控纯函数 + Notification 弹窗（mock Notification 注入）。
//
// 仓库无 vitest（轨道文本锁定技术栈），沿用 healthcheck.test.ts / FormEmbedPreviewPage.test.tsx
// 的内联断言风格。Node 环境无 window/localStorage/Notification，先垫最小桩再动态
// import 被测模块（notifyPrefs.ts 模块级有 window.__datasailSound 注册，必须先有 window）。
//
// 用法：cd frontend && npx jiti src/__tests__/notify.test.ts

async function main() {
  /* ---------- 环境桩（必须在 import '../lib/notify' 之前就位） ---------- */
  const g = globalThis as Record<string, unknown>
  if (!g.window) g.window = globalThis
  if (!g.localStorage) {
    const store = new Map<string, string>()
    g.localStorage = {
      getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
      setItem: (k: string, v: string) => void store.set(k, String(v)),
      removeItem: (k: string) => void store.delete(k),
    }
  }

  const {
    formNotifyTitle,
    formResponsesRoute,
    parseFormResponseEvent,
    shouldNotifyFormResponse,
    showFormResponseNotification,
    summarizeAnswers,
    __setFormTitleCacheForTest,
  } = await import('../lib/notify')
  type SseEvent = { seq: number; type: string; created_at: string; data: unknown }
  type FormResponseEventData = { form_id?: number; response_id?: number; answers?: Record<string, unknown> }
  type ShowNotifyOptions = { onActivate: (formId: number) => void; fields?: { id: number | string; label?: string }[] }
  type ShouldNotifyContext = {
    enabled: boolean
    permission: 'granted' | 'denied' | 'default' | 'unsupported'
    hidden: boolean
    onFormResponsesPage: boolean
    viewingFormId: number | null
  }

  let passed = 0
  let failed = 0

  function assert(name: string, ok: boolean, detail = '') {
    if (ok) {
      passed++
      console.log(`  PASS ${name}`)
    } else {
      failed++
      console.log(`  FAIL ${name}${detail ? ' [' + detail + ']' : ''}`)
    }
  }

  // ---------- 构造器 ----------

  const grantedCtx = (over: Partial<ShouldNotifyContext> = {}): ShouldNotifyContext => ({
    enabled: true,
    permission: 'granted',
    hidden: true,
    onFormResponsesPage: false,
    viewingFormId: null,
    ...over,
  })
  const evt = (over: Partial<FormResponseEventData> = {}): FormResponseEventData => ({
    form_id: 7,
    response_id: 42,
    answers: { 101: '张三' },
    ...over,
  })

  // ---------- 1. 权限分支 ----------

  assert('开关关闭 → 不弹', shouldNotifyFormResponse(grantedCtx({ enabled: false }), evt()) === false)
  assert('权限 default → 不弹', shouldNotifyFormResponse(grantedCtx({ permission: 'default' }), evt()) === false)
  assert('权限 denied → 不弹', shouldNotifyFormResponse(grantedCtx({ permission: 'denied' }), evt()) === false)
  assert('权限 unsupported → 不弹', shouldNotifyFormResponse(grantedCtx({ permission: 'unsupported' }), evt()) === false)
  assert('权限 granted → 弹', shouldNotifyFormResponse(grantedCtx(), evt()) === true)

  // ---------- 2. 事件过滤 ----------

  assert('事件缺 form_id → 不弹', shouldNotifyFormResponse(grantedCtx(), evt({ form_id: undefined })) === false)
  assert('事件 form_id 非数字 → 不弹', shouldNotifyFormResponse(grantedCtx(), { form_id: '7' as unknown as number }) === false)
  assert('正盯该表单回复页(前台) → 不弹', shouldNotifyFormResponse(
    grantedCtx({ hidden: false, onFormResponsesPage: true, viewingFormId: 7 }), evt(),
  ) === false)
  assert('该表单回复页但已切走(后台) → 弹', shouldNotifyFormResponse(
    grantedCtx({ hidden: true, onFormResponsesPage: true, viewingFormId: 7 }), evt(),
  ) === true)
  assert('在其他表单回复页 → 弹', shouldNotifyFormResponse(
    grantedCtx({ hidden: false, onFormResponsesPage: true, viewingFormId: 8 }), evt(),
  ) === true)
  assert('前台但不在回复页(如表单列表) → 弹', shouldNotifyFormResponse(
    grantedCtx({ hidden: false }), evt(),
  ) === true)

  // ---------- 3. SSE 事件解析 ----------

  const goodSse: SseEvent = { seq: 1, type: 'form_response.created', created_at: '', data: evt() }
  assert('SSE: form_response.created → 提取 data', parseFormResponseEvent(goodSse)?.form_id === 7)
  assert('SSE: 其他类型 → null', parseFormResponseEvent({ ...goodSse, type: 'notification.created' }) === null)
  assert('SSE: data 缺失 → null', parseFormResponseEvent({ ...goodSse, data: undefined }) === null)
  assert('SSE: data 非对象 → null', parseFormResponseEvent({ ...goodSse, data: 'x' }) === null)

  // ---------- 4. 降级路径（mock Notification） ----------

  /** 可注入的 Notification mock：记录实例本身（onclick 挂在实例上），权限/构造失败可编程 */
  function makeEnv(opts: { permission?: string; ctorThrows?: boolean; support?: boolean } = {}) {
    const created: FakeNotification[] = []
    class FakeNotification {
      static permission = opts.permission ?? 'granted'
      closed = false
      onclick: (() => void) | null = null
      title: string
      options?: NotificationOptions
      constructor(title: string, options?: NotificationOptions) {
        this.title = title
        this.options = options
        if (opts.ctorThrows) throw new Error('ctor boom')
        created.push(this)
      }
      close() {
        this.closed = true
      }
    }
    if (opts.support === false) delete g.Notification
    else g.Notification = FakeNotification
    return {
      created,
      restore() {
        delete g.Notification
      },
    }
  }

  const notifyOpts: ShowNotifyOptions = { onActivate: () => {} }
  const answerEvt = evt({ answers: { 101: '张三' } })

  {
    const env = makeEnv({ support: false })
    const ok = await showFormResponseNotification(7, answerEvt, notifyOpts)
    assert('Notification API 不存在(iOS 部分) → 静默降级 false', ok === false && env.created.length === 0)
    env.restore()
  }
  {
    const env = makeEnv({ permission: 'default' })
    const ok = await showFormResponseNotification(7, answerEvt, notifyOpts)
    assert('权限未授予 → 不弹 false', ok === false && env.created.length === 0)
    env.restore()
  }
  {
    __setFormTitleCacheForTest(7, '测试表单')
    const env = makeEnv({})
    const ok = await showFormResponseNotification(7, answerEvt, notifyOpts)
    const n = env.created[0]
    assert('granted → 弹出且标题含表单名', ok === true && n?.title.includes('测试表单') === true, JSON.stringify(n))
    assert('tag 按表单去重', n?.options?.tag === 'datasail:form-response:7')
    assert('body 含答案摘要', typeof n?.options?.body === 'string' && n.options.body.includes('张三'))
    // 点击 → focus + 跳转该表单回复页
    let activated: number | null = null
    let focused = false
    const w = globalThis as { focus: () => void }
    const origFocus = w.focus
    w.focus = () => {
      focused = true
    }
    void showFormResponseNotification(7, answerEvt, { onActivate: (id) => { activated = id } })
    await new Promise((r) => setTimeout(r, 0))
    const inst2 = env.created[env.created.length - 1]
    inst2.onclick?.()
    assert('通知点击 → onActivate(表单id)', activated === 7)
    assert('通知点击 → window.focus()', focused as boolean === true)
    g.focus = origFocus
    env.restore()
  }
  {
    const env = makeEnv({ ctorThrows: true })
    const ok = await showFormResponseNotification(7, answerEvt, notifyOpts)
    assert('构造抛错 → 静默降级 false', ok === false)
    env.restore()
  }

  // ---------- 5. 摘要与标题 ----------

  const FIELDS = [
    { id: 101, label: '姓名' },
    { id: 102, label: '部门' },
    { id: 103, label: '留言' },
  ]
  assert('摘要: 按字段顺序取前2个非空', summarizeAnswers({ 103: 'x', 101: '张三', 102: '平台' }, FIELDS) === '张三；平台')
  assert('摘要: 空值跳过', summarizeAnswers({ 101: '', 102: '平台' }, FIELDS) === '平台')
  assert('摘要: 全空 → 空串', summarizeAnswers({ 101: '' }, FIELDS) === '')
  assert('摘要: answers 缺失 → 空串', summarizeAnswers(undefined, FIELDS) === '')
  assert('摘要: 数组取首个', summarizeAnswers({ 101: ['a', 'b'] }, FIELDS) === 'a')
  assert('摘要: 空数组跳过', summarizeAnswers({ 101: [], 102: '平台' }, FIELDS) === '平台')
  assert('摘要: 对象值 → [N 项]', summarizeAnswers({ 101: { name: 'f.png' } }, FIELDS) === '[1 项]')
  assert('摘要: 超长截断', summarizeAnswers({ 101: '一'.repeat(80) }, FIELDS).length === 61)
  assert('摘要: 无字段定义兜底散值', summarizeAnswers({ k1: 'v1', k2: 'v2' }, []) === 'v1')
  assert('摘要: 布尔/数字转字符串', summarizeAnswers({ 101: 3, 102: true }, FIELDS) === '3；true')
  assert('标题: 表单名', formNotifyTitle('满意度调研') === '「满意度调研」有新回复')
  assert('标题: 缺省回退', formNotifyTitle(null) === '表单收到新回复')
  assert('路由: 回复页 hash', formResponsesRoute(7) === '#/forms/7/responses')

  // ---------- 总结 ----------

  console.log(`\n  TOTAL ${passed + failed}  PASSED ${passed}  FAILED ${failed}`)
  if (failed) process.exit(1)
}

void main()
