// 通用数据加载 hook：挂载自动拉取 + 手动 reload + 可选轮询。
// 收敛各页面重复的「useState + useEffect(load) + 列表操作后 load()」模式。
import { useCallback, useEffect, useRef, useState } from 'react'

export interface FetchState<T> {
  /** 最近一次成功拉取的数据；未加载过为 null */
  data: T | null
  setData: (d: T) => void
  /** 最近一次拉取失败的信息（页面按需展示；不展示也不影响其它逻辑） */
  error: string
  /** 是否仍在进行首次加载（轮询/手动刷新不置位） */
  loading: boolean
  reload: () => Promise<void>
}

export function useFetch<T>(
  fetcher: () => Promise<T>,
  deps: unknown[] = [],
  opts: { intervalMs?: number; onError?: (msg: string) => void } = {},
): FetchState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  // fetcher / onError 走 ref：reload 不因闭包变化而失效，effect 只关心 deps
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher
  const onErrorRef = useRef(opts.onError)
  onErrorRef.current = opts.onError

  const reload = useCallback(async () => {
    try {
      const d = await fetcherRef.current()
      setData(d)
      setError('')
      onErrorRef.current?.('')
    } catch (e: any) {
      const msg = e?.message || '加载失败'
      setError(msg)
      onErrorRef.current?.(msg)
    }
  }, [])

  // deps 做值比较（JSON 序列化），避免调用方内联数组字面量导致每次渲染重拉
  const depsKey = JSON.stringify(deps)
  const intervalMs = opts.intervalMs
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    reload().then(() => {
      if (!cancelled) setLoading(false)
    })
    if (!intervalMs) return
    const t = setInterval(reload, intervalMs)
    return () => {
      cancelled = true
      clearInterval(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [depsKey, intervalMs])

  return { data, setData, error, loading, reload }
}
