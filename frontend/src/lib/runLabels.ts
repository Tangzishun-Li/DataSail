export const SOURCE_LABEL: Record<string, string> = {
  open: '开放端口',
  debug: '试运行',
  schedule: '定时任务',
  webhook: 'Webhook',
  rerun: '重新运行',
  // Run35-B：分享链接参数化运行（source=share，监控页可查/可取消）
  share: '分享运行',
}

export const SOURCE_BADGE: Record<string, string> = {
  open: 'badge-blue',
  debug: '',
  schedule: 'badge-violet',
  webhook: 'badge-amber',
  rerun: 'badge-blue',
  share: 'badge-blue',
}

export const STATUS_LABEL: Record<string, string> = {
  ok: '成功',
  error: '失败',
  rate_limited: '限流',
  running: '运行中',
  cancelled: '已取消',
}
