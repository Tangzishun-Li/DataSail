// Run65-P7-5：表单数据同步配置面板
// 位置：编辑器右侧面板底部（表单设置区）
import { useState, useEffect, useCallback } from 'react'
import { formsApi } from '../api/client'
import { toast } from '../lib/toast'

interface SyncConfig {
  id: number
  form_id: number
  platform: string
  config_json: Record<string, any>
  field_mapping: Record<string, string>
  enabled: boolean
  sync_interval_minutes: number
  last_synced_at: string | null
  last_sync_status: string | null
  last_sync_count: number
}

interface SyncLog {
  id: number
  status: string
  record_count: number
  error_message: string | null
  duration_ms: number
  created_at: string
}

interface Props {
  formId: number
  fields: Array<{ id: string; label: string; type: string }>
}

const PLATFORMS = [
  { value: 'feishu', label: '飞书多维表格' },
  { value: 'airtable', label: 'Airtable' },
  { value: 'google_sheets', label: 'Google Sheets' },
]

const INTERVALS = [
  { value: 5, label: '每 5 分钟' },
  { value: 15, label: '每 15 分钟' },
  { value: 30, label: '每 30 分钟' },
  { value: 60, label: '每 1 小时' },
]

export default function FormSyncConfigPanel({ formId, fields }: Props) {
  const [config, setConfig] = useState<SyncConfig | null>(null)
  const [saving, setSaving] = useState(false)
  const [triggering, setTriggering] = useState(false)
  const [logs, setLogs] = useState<SyncLog[]>([])
  const [showLogs, setShowLogs] = useState(false)
  const [expanded, setExpanded] = useState(false)

  // 本地编辑状态
  const [platform, setPlatform] = useState('feishu')
  const [configJson, setConfigJson] = useState<Record<string, any>>({})
  const [fieldMapping, setFieldMapping] = useState<Record<string, string>>({})
  const [enabled, setEnabled] = useState(true)
  const [interval, setInterval] = useState(15)

  const loadConfig = useCallback(async () => {
    try {
      const res = await formsApi.getSyncConfig(formId)
      if (res) {
        setConfig(res)
        setPlatform(res.platform)
        setConfigJson(res.config_json || {})
        setFieldMapping(res.field_mapping || {})
        setEnabled(res.enabled)
        setInterval(res.sync_interval_minutes)
        setExpanded(true)
      }
    } catch {
      // 无配置：忽略
    }
  }, [formId])

  const loadLogs = useCallback(async () => {
    try {
      const res = await formsApi.getSyncLogs(formId, 20)
      setLogs(res)
    } catch {
      setLogs([])
    }
  }, [formId])

  useEffect(() => {
    loadConfig()
  }, [loadConfig])

  const handleSave = async () => {
    setSaving(true)
    try {
      const res = await formsApi.saveSyncConfig(formId, {
        platform,
        config_json: configJson,
        field_mapping: fieldMapping,
        enabled,
        sync_interval_minutes: interval,
      })
      setConfig(res)
      toast.success('同步配置已保存')
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleTrigger = async () => {
    setTriggering(true)
    try {
      const res = await formsApi.triggerSync(formId)
      if (res.success) {
        toast.success(`同步完成：推送 ${res.record_count} 条记录`)
      } else {
        toast.error(`同步失败：${res.error || '未知错误'}`)
      }
      loadConfig()
      loadLogs()
    } catch (e: any) {
      toast.error(e?.message || '触发同步失败')
    } finally {
      setTriggering(false)
    }
  }

  // P7-5 补充：测试连接（只读探活，不写数据）。未保存的配置先保存再测。
  const [testing, setTesting] = useState(false)
  const handleTestConnection = async () => {
    setTesting(true)
    try {
      let cfg = config
      if (!cfg) {
        cfg = await formsApi.saveSyncConfig(formId, {
          platform,
          config_json: configJson,
          field_mapping: fieldMapping,
          enabled,
          sync_interval_minutes: interval,
        })
        setConfig(cfg)
      }
      if (!cfg) return
      const res = await formsApi.testSyncConnection(formId, cfg.id)
      if (res.ok) {
        toast.success(`连接成功：${res.detail || res.platform}`)
      } else {
        toast.error(`连接失败：${res.error || '未知错误'}`)
      }
    } catch (e: any) {
      toast.error(e?.message || '测试连接失败')
    } finally {
      setTesting(false)
    }
  }

  const updateConfigField = (key: string, value: any) => {
    setConfigJson((prev) => ({ ...prev, [key]: value }))
  }

  const updateFieldMapping = (fieldId: string, columnName: string) => {
    setFieldMapping((prev) => {
      const next = { ...prev }
      if (columnName) {
        next[fieldId] = columnName
      } else {
        delete next[fieldId]
      }
      return next
    })
  }

  return (
    <div className="border-t border-[var(--border)]">
      {/* 标题栏 */}
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center justify-between px-3 py-2.5 text-left transition-colors hover:bg-[var(--bg-hover)]"
      >
        <div className="flex items-center gap-2">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.2" className="text-[var(--text-2)]">
            <path d="M7 1v12M3 5l4-4 4 4M3 9l4 4 4-4" />
          </svg>
          <span className="text-[12px] font-medium text-[var(--text)]">数据同步</span>
          {config?.enabled && (
            <span className="rounded bg-emerald-900/50 px-1.5 py-0.5 text-[9px] font-medium text-emerald-400">
              已启用
            </span>
          )}
          {config?.last_sync_status === 'failed' && (
            <span className="rounded bg-red-900/50 px-1.5 py-0.5 text-[9px] font-medium text-red-400">
              失败
            </span>
          )}
        </div>
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          className={`text-[var(--text-3)] transition-transform ${expanded ? 'rotate-180' : ''}`}
        >
          <path d="M2 4l3 3 3-3" />
        </svg>
      </button>

      {/* 配置区 */}
      {expanded && (
        <div className="flex flex-col gap-3 px-3 pb-3">
          {/* 启用开关 */}
          <label className="flex items-center justify-between">
            <span className="text-[11px] text-[var(--text-2)]">启用自动同步</span>
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
            />
          </label>

          {/* 目标平台 */}
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-[var(--text-2)]">目标平台</span>
            <select
              value={platform}
              onChange={(e) => setPlatform(e.target.value)}
              className="input h-8 text-[12px]"
            >
              {PLATFORMS.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
          </label>

          {/* 平台配置 */}
          {platform === 'feishu' && (
            <div className="flex flex-col gap-2">
              <div className="text-[10px] font-medium text-[var(--text-3)]">飞书多维表格配置</div>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">App ID</span>
                <input
                  type="text"
                  value={configJson.app_id || ''}
                  onChange={(e) => updateConfigField('app_id', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="cli_xxx"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">App Secret</span>
                <input
                  type="password"
                  value={configJson.app_secret || ''}
                  onChange={(e) => updateConfigField('app_secret', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="••••••"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">App Token (多维表格)</span>
                <input
                  type="text"
                  value={configJson.app_token || ''}
                  onChange={(e) => updateConfigField('app_token', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="bascnxxx"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Table ID</span>
                <input
                  type="text"
                  value={configJson.table_id || ''}
                  onChange={(e) => updateConfigField('table_id', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="tblxxx"
                />
              </label>
            </div>
          )}

          {platform === 'airtable' && (
            <div className="flex flex-col gap-2">
              <div className="text-[10px] font-medium text-[var(--text-3)]">Airtable 配置</div>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">API Key</span>
                <input
                  type="password"
                  value={configJson.api_key || ''}
                  onChange={(e) => updateConfigField('api_key', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="keyXXX"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Base ID</span>
                <input
                  type="text"
                  value={configJson.base_id || ''}
                  onChange={(e) => updateConfigField('base_id', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="appXXX"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Table ID</span>
                <input
                  type="text"
                  value={configJson.table_id || ''}
                  onChange={(e) => updateConfigField('table_id', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="tblXXX"
                />
              </label>
            </div>
          )}

          {platform === 'google_sheets' && (
            <div className="flex flex-col gap-2">
              <div className="text-[10px] font-medium text-[var(--text-3)]">Google Sheets 配置</div>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Service Account JSON</span>
                <textarea
                  value={configJson.service_account_json || ''}
                  onChange={(e) => updateConfigField('service_account_json', e.target.value)}
                  className="input h-20 text-[11px] font-mono"
                  placeholder='{"type": "service_account", ...}'
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Spreadsheet ID</span>
                <input
                  type="text"
                  value={configJson.spreadsheet_id || ''}
                  onChange={(e) => updateConfigField('spreadsheet_id', e.target.value)}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">Sheet Name</span>
                <input
                  type="text"
                  value={configJson.sheet_name || ''}
                  onChange={(e) => updateConfigField('sheet_name', e.target.value)}
                  className="input h-8 text-[12px]"
                  placeholder="Sheet1"
                />
              </label>
            </div>
          )}

          {/* 字段映射 */}
          <div className="flex flex-col gap-2">
            <div className="text-[10px] font-medium text-[var(--text-3)]">字段映射（表单字段 → 外部列名）</div>
            {fields.filter((f) => f.type !== 'section').length === 0 ? (
              <div className="rounded border border-dashed border-[var(--border)] py-2 text-center text-[10px] text-[var(--text-3)]">
                暂无字段
              </div>
            ) : (
              <div className="flex flex-col gap-1.5">
                {fields.filter((f) => f.type !== 'section').map((f) => (
                  <div key={f.id} className="flex items-center gap-2">
                    <span className="w-20 truncate text-[10px] text-[var(--text-2)]" title={f.label}>
                      {f.label}
                    </span>
                    <input
                      type="text"
                      value={fieldMapping[f.id] || ''}
                      onChange={(e) => updateFieldMapping(f.id, e.target.value)}
                      className="input h-6 flex-1 text-[10px] font-mono"
                      placeholder={f.id}
                    />
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 同步频率 */}
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-[var(--text-2)]">同步频率</span>
            <select
              value={interval}
              onChange={(e) => setInterval(Number(e.target.value))}
              className="input h-8 text-[12px]"
            >
              {INTERVALS.map((i) => (
                <option key={i.value} value={i.value}>{i.label}</option>
              ))}
            </select>
          </label>

          {/* 上次同步信息 */}
          {config?.last_synced_at && (
            <div className="rounded border border-[var(--border)] bg-[var(--bg0)] p-2 text-[10px] text-[var(--text-3)]">
              <div>上次同步：{new Date(config.last_synced_at).toLocaleString('zh-CN')}</div>
              <div>状态：{config.last_sync_status === 'success' ? '✅ 成功' : '❌ 失败'}</div>
              <div>推送：{config.last_sync_count} 条</div>
            </div>
          )}

          {/* 操作按钮 */}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="btn btn-primary h-7 flex-1 text-[11px]"
            >
              {saving ? '保存中...' : '保存配置'}
            </button>
            <button
              type="button"
              onClick={handleTestConnection}
              disabled={testing}
              className="btn btn-ghost h-7 flex-1 text-[11px]"
              title="测试目标平台连通性（只读探活）"
            >
              {testing ? '测试中...' : '测试连接'}
            </button>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={handleTrigger}
              disabled={triggering || !config?.enabled}
              className="btn btn-ghost h-7 flex-1 text-[11px]"
              title="手动触发一次同步"
            >
              {triggering ? '同步中...' : '立即同步'}
            </button>
          </div>

          {/* 同步日志 */}
          <button
            type="button"
            onClick={() => { setShowLogs(!showLogs); if (!showLogs) loadLogs() }}
            className="text-[10px] text-[var(--accent)] hover:underline"
          >
            {showLogs ? '隐藏日志' : '查看同步日志'}
          </button>
          {showLogs && (
            <div className="flex max-h-32 flex-col gap-1 overflow-y-auto rounded border border-[var(--border)] bg-[var(--bg0)] p-2">
              {logs.length === 0 ? (
                <div className="text-[10px] text-[var(--text-3)]">暂无日志</div>
              ) : (
                logs.map((log) => (
                  <div key={log.id} className="flex items-center gap-2 text-[10px]">
                    <span className={log.status === 'success' ? 'text-emerald-400' : 'text-red-400'}>
                      {log.status === 'success' ? '✓' : '✗'}
                    </span>
                    <span className="text-[var(--text-3)]">
                      {new Date(log.created_at).toLocaleString('zh-CN')}
                    </span>
                    <span className="text-[var(--text-2)]">{log.record_count} 条</span>
                    {log.error_message && (
                      <span className="truncate text-red-400" title={log.error_message}>
                        {log.error_message}
                      </span>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
