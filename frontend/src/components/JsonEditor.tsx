import { useEffect, useRef } from 'react'
import { EditorState, Transaction } from '@codemirror/state'
import {
  EditorView,
  drawSelection,
  dropCursor,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import {
  bracketMatching,
  foldGutter,
  foldKeymap,
  HighlightStyle,
  indentOnInput,
  syntaxHighlighting,
} from '@codemirror/language'
import { lintGutter, linter } from '@codemirror/lint'
import { json, jsonParseLinter } from '@codemirror/lang-json'
import { tags } from '@lezer/highlight'

/* C5：JSON 语法高亮 + 行号（CodeMirror 6，只启用 json 语言）。配色与页面深色主题一致。 */
const jsonHighlight = HighlightStyle.define([
  { tag: tags.propertyName, color: '#7dd3fc' }, // 键名：浅蓝
  { tag: tags.string, color: '#86efac' }, // 字符串：应用绿
  { tag: tags.number, color: '#fbbf24' }, // 数字：琥珀
  { tag: [tags.bool, tags.null], color: '#c4b5fd' }, // 布尔/空：紫
  { tag: [tags.brace, tags.squareBracket, tags.separator], color: '#6f6f78' }, // 标点：灰
  { tag: tags.invalid, color: '#f87171' },
])

const editorTheme = EditorView.theme(
  {
    '&': { height: '100%', backgroundColor: '#151517', color: '#d4d4d8', fontSize: '12px' },
    '.cm-scroller': {
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace",
      lineHeight: '1.625',
    },
    '.cm-content': { padding: '12px 0' },
    '.cm-cursor': { borderLeftColor: '#e4e4e7' },
    '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
      backgroundColor: '#2c3650',
    },
    '.cm-gutters': {
      backgroundColor: '#151517',
      color: '#5c5c66',
      border: 'none',
      borderRight: '1px solid #232327',
    },
    '.cm-lineNumbers .cm-gutterElement': { padding: '0 10px 0 14px' },
    '.cm-activeLineGutter': { backgroundColor: '#1d1d21', color: '#8a8a92' },
    '.cm-activeLine': { backgroundColor: '#19191d' },
    '.cm-foldGutter .cm-gutterElement': { color: '#6f6f78', cursor: 'pointer' },
    /* lint 诊断：红色波浪线 + 深色 tooltip */
    '.cm-lintRange-error': { textDecoration: 'underline wavy #f87171 1px' },
    '.cm-tooltip': {
      backgroundColor: '#232327',
      border: '1px solid #3f3f46',
      color: '#e4e4e7',
      fontSize: '11px',
    },
    '.cm-tooltip .cm-tooltip-arrow:before': { borderTopColor: '#3f3f46' },
    '.cm-tooltip .cm-tooltip-arrow:after': { borderTopColor: '#232327' },
    '.cm-diagnostic': { padding: '3px 6px' },
  },
  { dark: true },
)

interface JsonEditorProps {
  value: string
  onChange: (text: string) => void
}

/**
 * C5：JSON 双轨编辑的专业编辑器。
 * 语法高亮 + 行号 + 代码折叠 + 实时 lint（jsonParseLinter）+ 括号匹配。
 * 保留外部受控语义：value 变化（格式化/切换模式）会同步进编辑器；用户输入经 onChange 回传。
 */
export default function JsonEditor({ value, onChange }: JsonEditorProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const viewRef = useRef<EditorView | null>(null)
  const onChangeRef = useRef(onChange)
  onChangeRef.current = onChange
  /** 最近一次由编辑器自身 emit 出去的文本：用于区分「外部 value 变更」与「自身输入回传」，
   *  避免受控回环（快速连续输入时 React 渲染的 value 是旧快照，sync effect 不能拿它覆盖 doc）。 */
  const lastEmittedRef = useRef('')

  // 仅挂载一次（StrictMode 双挂载由 cleanup 兜底）
  useEffect(() => {
    const state = EditorState.create({
      doc: value,
      extensions: [
        lineNumbers(),
        highlightActiveLineGutter(),
        highlightActiveLine(),
        foldGutter(),
        drawSelection(),
        dropCursor(),
        EditorState.allowMultipleSelections.of(true),
        indentOnInput(),
        bracketMatching(),
        history(),
        json(),
        linter(jsonParseLinter(), { delay: 400 }),
        lintGutter(),
        syntaxHighlighting(jsonHighlight),
        editorTheme,
        keymap.of([...defaultKeymap, ...historyKeymap, ...foldKeymap, indentWithTab]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            const text = update.state.doc.toString()
            lastEmittedRef.current = text
            onChangeRef.current(text)
          }
        }),
      ],
    })
    const view = new EditorView({ state, parent: containerRef.current! })
    viewRef.current = view
    // 测试钩子（e2e）：CM6 虚拟滚动下 DOM 只渲染可视行，innerText 读不到完整文档，经此读 doc
    ;(view.dom as HTMLElement & { __jsonEditorView?: EditorView }).__jsonEditorView = view
    return () => {
      delete (view.dom as HTMLElement & { __jsonEditorView?: EditorView }).__jsonEditorView
      view.destroy()
      viewRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 外部 value 变化（格式化 / 切换模式）→ 同步进编辑器；不进 undo 历史，避免 Ctrl+Z 撤销「格式化」
  useEffect(() => {
    const view = viewRef.current
    if (!view) return
    const cur = view.state.doc.toString()
    // value 若是我们刚 emit 出去的（自身输入回传），doc 才是最新，跳过以免覆盖输入中的内容
    if (cur !== value && value !== lastEmittedRef.current) {
      view.dispatch({
        changes: { from: 0, to: cur.length, insert: value },
        annotations: Transaction.addToHistory.of(false),
      })
    }
  }, [value])

  return <div ref={containerRef} className="min-h-0 flex-1 overflow-hidden bg-[var(--bg0)]" />
}
