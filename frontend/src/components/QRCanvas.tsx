// 二维码画布组件（Run45-A）：懒加载 qrcode 包（动态 import → 独立 chunk，不进首屏主包），
// 白底深色码，尺寸可配；value（完整 URL）变化时重绘；供 ShareDialog 小码 + SharePage 放大码复用。
// 依赖说明：qrcode@1.5.4（~232K 解包，浏览器侧经 browser 字段仅引 lib/browser.js，
// 打包后 chunk 约 60KB min / ~20KB gzip——远小于 echarts 等既有依赖，属轻量方案）。
import { useEffect, useRef } from 'react'

export default function QRCanvas({
  value,
  size = 112,
  ariaLabel = '二维码',
  testId,
  caption,
}: {
  /** 二维码内容（完整 URL） */
  value: string
  /** 渲染尺寸 px（默认 112） */
  size?: number
  ariaLabel?: string
  /** data-testid（冒烟断言用） */
  testId?: string
  /** 二维码下方小字（如「手机扫码打开」），可空 */
  caption?: string
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)

  useEffect(() => {
    let disposed = false
    const canvas = canvasRef.current
    if (!canvas || !value) return
    ;(async () => {
      const { default: QRCode } = await import('qrcode')
      if (disposed) return
      await QRCode.toCanvas(canvas, value, {
        width: size,
        margin: 1,
        errorCorrectionLevel: 'M',
        color: { dark: '#111827', light: '#ffffff' },
      })
    })()
    return () => {
      disposed = true
    }
  }, [value, size])

  return (
    <div className="flex shrink-0 flex-col items-center gap-1">
      <canvas
        ref={canvasRef}
        width={size}
        height={size}
        role="img"
        aria-label={ariaLabel}
        data-testid={testId}
        className="rounded-md bg-white"
        style={{ width: size, height: size }}
      />
      {caption && <span className="text-[10px] leading-none text-[var(--text-3)]">{caption}</span>}
    </div>
  )
}
