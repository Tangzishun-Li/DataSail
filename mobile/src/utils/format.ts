/**
 * DataSail 移动端 — 时间/字节格式化（A2）
 *
 * 从 frontend/src/lib/format.ts + src/lib/time.ts 同名逻辑移植核对（架构 §1）：
 * 后端 SQLite 存 UTC、FastAPI 序列化为无时区后缀的 naive ISO 串
 * （如 2026-08-10T03:43:04）。JS 对无后缀 ISO 按本地时间解析会整体偏移，
 * 故解析前统一补 Z 按 UTC 处理。
 */

/** 服务端 naive/带偏移 ISO 串 → Date；非法输入返回 null */
export function parseServerTime(iso: string | null | undefined): Date | null {
  if (!iso) {
    return null;
  }
  const s = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}

const pad2 = (n: number): string => String(n).padStart(2, '0');

/**
 * 相对时间：1 分钟内「刚刚」/ 1 小时内「N 分钟前」/ 24 小时内「N 小时前」，
 * 更早给绝对时间 YYYY-MM-DD HH:MM。空值/非法返回 '—'。
 */
export function formatRelativeTime(iso: string | null | undefined): string {
  const d = parseServerTime(iso);
  if (!d) {
    return '—';
  }
  const diff = Date.now() - d.getTime();
  if (diff < 60_000) {
    return '刚刚';
  }
  if (diff < 3_600_000) {
    return `${Math.floor(diff / 60_000)} 分钟前`;
  }
  if (diff < 86_400_000) {
    return `${Math.floor(diff / 3_600_000)} 小时前`;
  }
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(
    d.getHours(),
  )}:${pad2(d.getMinutes())}`;
}

/** 字节格式化：B / KB / MB / GB，≥1024 进位保留一位小数。 */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 ** 2) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  if (bytes < 1024 ** 3) {
    return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  }
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}
