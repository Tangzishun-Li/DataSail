import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'

interface SSOConfig {
  id: number
  provider_name: string
  provider_type: string
  client_id: string
  client_secret_set: boolean
  issuer_url: string
  authorize_url: string
  token_url: string
  userinfo_url: string
  jwks_url: string
  redirect_uri: string
  scopes: string[]
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

interface SSOForm {
  provider_name: string
  provider_type: string
  client_id: string
  client_secret: string
  issuer_url: string
  authorize_url: string
  token_url: string
  userinfo_url: string
  jwks_url: string
  redirect_uri: string
  scopes: string
  is_active: boolean
}

const EMPTY_FORM: SSOForm = {
  provider_name: '',
  provider_type: 'oidc',
  client_id: '',
  client_secret: '',
  issuer_url: '',
  authorize_url: '',
  token_url: '',
  userinfo_url: '',
  jwks_url: '',
  redirect_uri: '',
  scopes: 'openid profile email',
  is_active: true,
}

export default function SSOConfigPage() {
  const [configs, setConfigs] = useState<SSOConfig[]>([])
  const [form, setForm] = useState<SSOForm>({ ...EMPTY_FORM })
  const [editingId, setEditingId] = useState<number | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    try {
      const data = await api<SSOConfig[]>('/api/sso/configs')
      setConfigs(data)
    } catch (e: any) {
      setError(e.message || '加载失败')
    }
  }, [])

  useEffect(() => { load() }, [load])

  const startCreate = () => {
    setForm({ ...EMPTY_FORM })
    setEditingId(null)
    setShowForm(true)
    setError('')
  }

  const startEdit = (c: SSOConfig) => {
    setForm({
      provider_name: c.provider_name,
      provider_type: c.provider_type,
      client_id: c.client_id,
      client_secret: '',  // 空 = 不修改
      issuer_url: c.issuer_url,
      authorize_url: c.authorize_url,
      token_url: c.token_url,
      userinfo_url: c.userinfo_url,
      jwks_url: c.jwks_url,
      redirect_uri: c.redirect_uri,
      scopes: c.scopes.join(' '),
      is_active: c.is_active,
    })
    setEditingId(c.id)
    setShowForm(true)
    setError('')
  }

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      const payload: Record<string, any> = {
        ...form,
        scopes: form.scopes.split(/\s+/).filter(Boolean),
      }
      if (editingId) {
        if (!payload.client_secret) delete payload.client_secret
        await api(`/api/sso/configs/${editingId}`, { method: 'PUT', body: JSON.stringify(payload) })
      } else {
        await api('/api/sso/configs', { method: 'POST', body: JSON.stringify(payload) })
      }
      setShowForm(false)
      await load()
    } catch (e: any) {
      setError(e.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const remove = async (id: number) => {
    if (!confirm('确定删除此 SSO 配置？')) return
    try {
      await api(`/api/sso/configs/${id}`, { method: 'DELETE' })
      await load()
    } catch (e: any) {
      setError(e.message || '删除失败')
    }
  }

  const inputCls = 'input h-9 w-full rounded-lg text-[13px]'
  const labelCls = 'block'
  const labelText = 'mb-1 block text-[11px] font-medium text-(--text-2)'

  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-lg font-semibold text-(--text)">SSO 企业登录配置</h1>
        <button className="btn btn-primary" onClick={startCreate}>新增配置</button>
      </div>

      {error && <div className="alert alert-error mb-4">{error}</div>}

      {configs.length === 0 && !showForm && (
        <div className="rounded-lg border border-dashed border-(--border) bg-(--bg-inset)/60 p-8 text-center text-sm text-(--text-3)">
          暂无 SSO 配置。点击「新增配置」添加企业身份提供商。
        </div>
      )}

      {configs.map((c) => (
        <div key={c.id} className="mb-3 rounded-lg border border-(--border) bg-(--bg2) p-4">
          <div className="flex items-center justify-between">
            <div>
              <span className="font-medium text-(--text)">{c.provider_name}</span>
              <span className="ml-2 rounded-full px-2 py-0.5 text-[10px] font-medium bg-(--bg3) text-(--text-3)">{c.provider_type.toUpperCase()}</span>
              {!c.is_active && <span className="ml-2 rounded-full px-2 py-0.5 text-[10px] font-medium bg-amber-500/20 text-amber-400">已禁用</span>}
            </div>
            <div className="flex gap-2">
              <button className="btn text-xs" onClick={() => startEdit(c)}>编辑</button>
              <button className="btn text-xs text-red-400 hover:text-red-300" onClick={() => remove(c.id)}>删除</button>
            </div>
          </div>
          <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] text-(--text-3)">
            <span>Client ID: {c.client_id}</span>
            <span>Client Secret: {c.client_secret_set ? '***已设置***' : '未设置'}</span>
            <span className="col-span-2 truncate">Issuer: {c.issuer_url}</span>
          </div>
        </div>
      ))}

      {showForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="ds-glass w-full max-w-lg rounded-xl p-6 shadow-xl" style={{ maxHeight: '90vh', overflowY: 'auto' }}>
            <h2 className="mb-4 text-base font-semibold text-(--text)">{editingId ? '编辑 SSO 配置' : '新增 SSO 配置'}</h2>
            <div className="grid grid-cols-2 gap-3">
              <label className={labelCls}><span className={labelText}>提供商名称</span><input className={inputCls} value={form.provider_name} onChange={(e) => setForm({ ...form, provider_name: e.target.value })} placeholder="Azure AD / Okta / Authing" /></label>
              <label className={labelCls}><span className={labelText}>协议类型</span><select className={inputCls} value={form.provider_type} onChange={(e) => setForm({ ...form, provider_type: e.target.value })}><option value="oidc">OIDC</option><option value="saml" disabled>SAML（预留）</option></select></label>
              <label className={labelCls}><span className={labelText}>Client ID</span><input className={inputCls} value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} /></label>
              <label className={labelCls}><span className={labelText}>Client Secret</span><input className={inputCls} type="password" value={form.client_secret} onChange={(e) => setForm({ ...form, client_secret: e.target.value })} placeholder={editingId ? '留空不修改' : ''} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>Issuer URL</span><input className={inputCls} value={form.issuer_url} onChange={(e) => setForm({ ...form, issuer_url: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>Authorize URL</span><input className={inputCls} value={form.authorize_url} onChange={(e) => setForm({ ...form, authorize_url: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>Token URL</span><input className={inputCls} value={form.token_url} onChange={(e) => setForm({ ...form, token_url: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>UserInfo URL</span><input className={inputCls} value={form.userinfo_url} onChange={(e) => setForm({ ...form, userinfo_url: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>JWKS URL（可选）</span><input className={inputCls} value={form.jwks_url} onChange={(e) => setForm({ ...form, jwks_url: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>Redirect URI（可选，留空自动构建）</span><input className={inputCls} value={form.redirect_uri} onChange={(e) => setForm({ ...form, redirect_uri: e.target.value })} /></label>
              <label className={`${labelCls} col-span-2`}><span className={labelText}>Scopes（空格分隔）</span><input className={inputCls} value={form.scopes} onChange={(e) => setForm({ ...form, scopes: e.target.value })} /></label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /><span className="text-[13px] text-(--text-2)">启用</span></label>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn" onClick={() => setShowForm(false)}>取消</button>
              <button className="btn btn-primary" onClick={save} disabled={saving}>{saving ? '保存中…' : '保存'}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
