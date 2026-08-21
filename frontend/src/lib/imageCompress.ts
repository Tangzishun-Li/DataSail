// Run65-P8-4：图片压缩工具（纯函数，无框架依赖）
// createImageBitmap + canvas 等比缩放导出 JPEG；
// 原图 ≤ thresholdKB 直接返回不压；无法 decode 的格式（HEIC 等）原样透传。

export interface CompressOptions {
  /** 最长边像素上限，超过则等比缩放，默认 1600 */
  maxEdge?: number
  /** JPEG 质量 0-1，默认 0.8 */
  quality?: number
  /** 原图体积阈值（KB），≤ 该值直接返回不压，默认 500 */
  thresholdKB?: number
}

export interface CompressResult {
  /** 压缩后的 blob（阈值内/透传/回退时为原文件引用） */
  blob: Blob
  /** 缩放后尺寸；未解码（阈值内/透传）时为 0 */
  width: number
  height: number
  originalSize: number
  compressedSize: number
}

const DEFAULTS: Required<CompressOptions> = { maxEdge: 1600, quality: 0.8, thresholdKB: 500 }

function passthrough(file: Blob): CompressResult {
  return { blob: file, width: 0, height: 0, originalSize: file.size, compressedSize: file.size }
}

/** 是否为图片文件 */
export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/')
}

/** 是否需要压缩：图片 且 超过阈值 */
export function shouldCompress(file: File, thresholdKB: number = DEFAULTS.thresholdKB): boolean {
  return isImageFile(file) && file.size > thresholdKB * 1024
}

/**
 * 压缩图片文件：超阈值图片等比缩放（最长边 ≤ maxEdge）后导出 JPEG。
 * - 阈值内直接返回原文件（不解码）
 * - 无法 decode（HEIC 等）或压缩后反而变大 → 原样透传
 */
export async function compressImage(file: File, options: CompressOptions = {}): Promise<CompressResult> {
  const { maxEdge, quality, thresholdKB } = { ...DEFAULTS, ...options }
  if (!shouldCompress(file, thresholdKB)) return passthrough(file)

  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(file)
  } catch {
    // HEIC 等浏览器无法解码的格式：原样透传，由后端按原文件处理
    return passthrough(file)
  }

  try {
    const longest = Math.max(bitmap.width, bitmap.height)
    const scale = longest > maxEdge ? maxEdge / longest : 1
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))

    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) return passthrough(file)
    ctx.drawImage(bitmap, 0, 0, width, height)

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', quality),
    )
    // toBlob 失败或压缩后没有变小 → 用原图
    if (!blob || blob.size >= file.size) return passthrough(file)
    return { blob, width, height, originalSize: file.size, compressedSize: blob.size }
  } finally {
    bitmap.close()
  }
}

/** 体积格式化：3.2MB / 410KB / 812B */
export function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)}KB`
  return `${bytes}B`
}
