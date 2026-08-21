// P7-3：嵌入代码片段生成（纯函数，供 FormEmbedPreviewPage 与内联单测共用）
export interface EmbedOptions {
  height: number
  locale: 'zh' | 'en'
  theme: 'default'
  afterSubmit: 'message' | 'redirect' | 'close'
}

/** iframe 直嵌片段 */
export function iframeSnippet(baseUrl: string, token: string, opts: EmbedOptions): string {
  return `<iframe src="${baseUrl}/form/${encodeURIComponent(token)}/embed" width="100%" height="${opts.height}" frameborder="0" style="border:0;border-radius:8px;" loading="lazy"></iframe>`
}

/** JS SDK 内嵌片段（高度自适应 + 提交回调） */
export function sdkInlineSnippet(baseUrl: string, token: string, opts: EmbedOptions): string {
  return `<div id="datasail-form"></div>
<script src="${baseUrl}/form/${encodeURIComponent(token)}/sdk.js" async></script>
<script>
  window.DatasailForm.mount('#datasail-form', { height: ${opts.height} });
</script>`
}

/** SDK 弹窗模式片段（window.open 独立填写页，规避严格 CSP 的 iframe 限制） */
export function sdkPopupSnippet(baseUrl: string, token: string, opts: EmbedOptions): string {
  return `<button id="ds-open-form">填写表单</button>
<script>
  document.getElementById('ds-open-form').onclick = function () {
    window.open('${baseUrl}/form/${encodeURIComponent(token)}?lang=${opts.locale}', 'datasail-form', 'width=520,height=680');
  };
</script>`
}
