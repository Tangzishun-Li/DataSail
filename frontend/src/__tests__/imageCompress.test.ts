/**
 * imageCompress.test.ts — P8-4 图片压缩内联单元测试。
 *
 * 仓库无 vitest（轨道文本锁定技术栈），遵循 FormEmbedPreviewPage.test.tsx 的
 * jiti 内联断言风格：npx jiti frontend/src/__tests__/imageCompress.test.ts
 *
 * jsdom/Node 无 canvas 与 createImageBitmap，策略：
 * - 纯逻辑（阈值判断 / 透传 / 格式化）直接断言
 * - decode 路径通过注入 globalThis.createImageBitmap + document.createElement mock 走通，
 *   并在用例开头显式声明该 mock 策略（轨道要求）
 */
import { compressImage, formatSize, isImageFile, shouldCompress } from '../lib/imageCompress'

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

function makeFile(size: number, type = 'image/jpeg', name = 'photo.jpg'): File {
  return new File([new Uint8Array(size)], name, { type })
}

// ---------- 纯逻辑：isImageFile / shouldCompress ----------

assert('isImageFile: jpeg 为图片', isImageFile(makeFile(10, 'image/jpeg')))
assert('isImageFile: png 为图片', isImageFile(makeFile(10, 'image/png')))
assert('isImageFile: pdf 非图片', !isImageFile(makeFile(10, 'application/pdf', 'a.pdf')))

assert('shouldCompress: 600KB 图片超阈值 → 压缩', shouldCompress(makeFile(600 * 1024)))
assert('shouldCompress: 400KB 图片阈值内 → 不压', !shouldCompress(makeFile(400 * 1024)))
assert('shouldCompress: 大 PDF 非图片 → 不压', !shouldCompress(makeFile(8 * 1024 * 1024, 'application/pdf', 'a.pdf')))
assert('shouldCompress: 自定义阈值生效', shouldCompress(makeFile(300 * 1024), 200))

// ---------- formatSize ----------

assert('formatSize: MB 一位小数', formatSize(3.24 * 1024 * 1024) === '3.2MB')
assert('formatSize: KB 取整', formatSize(410 * 1024) === '410KB')
assert('formatSize: B 原样', formatSize(812) === '812B')

// ---------- compressImage：阈值内不压 ----------

const smallImg = makeFile(100 * 1024)
const r1 = await compressImage(smallImg)
assert('compressImage: 阈值内返回原文件引用', r1.blob === (smallImg as unknown as Blob))
assert('compressImage: 阈值内尺寸为 0', r1.width === 0 && r1.height === 0)
assert('compressImage: 阈值内体积不变', r1.originalSize === r1.compressedSize && r1.originalSize === 100 * 1024)

// ---------- compressImage：非图片透传 ----------

const pdf = makeFile(2 * 1024 * 1024, 'application/pdf', 'doc.pdf')
const r2 = await compressImage(pdf)
assert('compressImage: 非图片原样透传', r2.blob === (pdf as unknown as Blob) && r2.compressedSize === pdf.size)

/*
 * ---------- decode 路径（mock canvas） ----------
 * Node/jiti 无 DOM（无 document/createImageBitmap）：注入最小 mock——
 * bitmap 返回固定尺寸；document.createElement('canvas') 返回带
 * getContext/toBlob 的假 canvas，toBlob 回调一个真实 Blob。
 */
function makeMockCanvas(blobOr: Blob | null) {
  return {
    width: 0,
    height: 0,
    getContext: () => ({ drawImage: () => {} }),
    toBlob: (cb: (b: Blob | null) => void) => cb(blobOr),
  }
}
;(globalThis as any).document ??= {}
;(document as any).createElement = (tag: string) =>
  tag === 'canvas' ? makeMockCanvas(new Blob([new Uint8Array(410 * 1024)], { type: 'image/jpeg' })) : {}
;(globalThis as any).createImageBitmap = async () => ({ width: 3200, height: 2400, close: () => {} })

const bigImg = makeFile(3.2 * 1024 * 1024)
const r3 = await compressImage(bigImg)
assert('compressImage: 超阈值走压缩路径', r3.blob !== (bigImg as unknown as Blob))
assert('compressImage: 返回压缩后体积', r3.compressedSize === 410 * 1024)
assert('compressImage: originalSize 记录原图', r3.originalSize === Math.floor(3.2 * 1024 * 1024))
assert('compressImage: 等比缩到 maxEdge=1600', r3.width === 1600 && r3.height === 1200)

// 小图（未超 maxEdge）只转格式不缩放
;(globalThis as any).createImageBitmap = async () => ({ width: 800, height: 600, close: () => {} })
;(document as any).createElement = (tag: string) =>
  tag === 'canvas' ? makeMockCanvas(new Blob([new Uint8Array(200 * 1024)], { type: 'image/jpeg' })) : {}
const midImg = makeFile(600 * 1024)
const r4 = await compressImage(midImg)
assert('compressImage: 小于 maxEdge 不缩放', r4.width === 800 && r4.height === 600)
assert('compressImage: 仅转码也记录体积变化', r4.compressedSize === 200 * 1024 && r4.compressedSize < r4.originalSize)

// decode 失败（HEIC）：原样透传
delete (globalThis as any).createImageBitmap
const heic = makeFile(3 * 1024 * 1024, 'image/heic', 'p.heic')
const r5 = await compressImage(heic)
assert('compressImage: HEIC 无法 decode → 透传', r5.blob === (heic as unknown as Blob))

// toBlob 返回 null → 透传兜底
;(globalThis as any).createImageBitmap = async () => ({ width: 3200, height: 2400, close: () => {} })
;(document as any).createElement = (tag: string) => (tag === 'canvas' ? makeMockCanvas(null) : {})
const r6 = await compressImage(bigImg)
assert('compressImage: toBlob 失败 → 透传兜底', r6.blob === (bigImg as unknown as Blob))

// ---------- 总结 ----------

console.log(`\n  TOTAL ${passed + failed}  PASSED ${passed}  FAILED ${failed}`)
if (failed) process.exit(1)
