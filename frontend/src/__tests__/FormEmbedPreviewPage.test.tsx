/**
 * FormEmbedPreviewPage.test.tsx — P7-3 嵌入 SDK 内联单元测试。
 *
 * 仓库无 vitest（轨道文本锁定技术栈），遵循 healthcheck.test.ts 的内联断言风格：
 * 纯函数逻辑（代码片段生成）直接断言；React 组件渲染由 tsc 类型检查 + e2e 冒烟覆盖。
 *
 * 用法：npx jiti frontend/src/__tests__/FormEmbedPreviewPage.test.tsx
 * （jiti 是仓库现有依赖的 TS 执行器，见 node_modules/.bin/jiti）
 */
import { iframeSnippet, sdkInlineSnippet, sdkPopupSnippet, type EmbedOptions } from '../pages/form/FormEmbedPreviewPage.shared'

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

const BASE = 'https://ds.example.com'
const TOKEN = 'abc123TOKEN'
const OPTS: EmbedOptions = { height: 600, locale: 'zh', theme: 'default', afterSubmit: 'message' }

// ---------- iframe 片段 ----------

const iframe = iframeSnippet(BASE, TOKEN, OPTS)
assert('iframe: 包含 embed URL', iframe.includes(`${BASE}/form/${TOKEN}/embed`))
assert('iframe: 包含高度', iframe.includes(`height="${OPTS.height}"`))
assert('iframe: 宽度 100%', iframe.includes('width="100%"'))
assert('iframe: token 特殊字符转义', iframeSnippet(BASE, "a'b\"c", OPTS).includes('a\'b%22c'))

// ---------- SDK 内嵌片段 ----------

const inline = sdkInlineSnippet(BASE, TOKEN, OPTS)
assert('sdk-inline: 包含 sdk.js 地址', inline.includes(`${BASE}/form/${TOKEN}/sdk.js`))
assert('sdk-inline: 包含容器 div', inline.includes('<div id="datasail-form"></div>'))
assert('sdk-inline: 包含 mount 调用', inline.includes('DatasailForm.mount'))
assert('sdk-inline: 包含高度配置', inline.includes(`height: ${OPTS.height}`))
assert('sdk-inline: selector 一致', inline.includes("'#datasail-form'"))

// ---------- SDK 弹窗片段 ----------

const popup = sdkPopupSnippet(BASE, TOKEN, OPTS)
assert('sdk-popup: 包含触发按钮', popup.includes('ds-open-form'))
assert('sdk-popup: window.open 打开填写页', popup.includes(`window.open('${BASE}/form/${TOKEN}`))
assert('sdk-popup: 携带语言参数', popup.includes(`lang=${OPTS.locale}`))
assert('sdk-popup: 窗口尺寸', popup.includes('width=520,height=680'))

// ---------- 总结 ----------

console.log(`\n  TOTAL ${passed + failed}  PASSED ${passed}  FAILED ${failed}`)
if (failed) process.exit(1)
