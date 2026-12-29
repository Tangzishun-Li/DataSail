// 指南可从应用、静态介绍页或离线目录直接打开。全文检索只读当前文档。
(() => {
  'use strict'
  const one = (selector, parent = document) => parent.querySelector(selector)
  const all = (selector, parent = document) => [...parent.querySelectorAll(selector)]
  const make = (tag, text) => {
    const el = document.createElement(tag)
    if (text != null) el.textContent = text
    return el
  }
  const root = document.documentElement
  const params = new URLSearchParams(location.search)
  const app = root.dataset.site === 'app'
  const fromSource = location.protocol === 'file:' && /\/frontend\/public\/guide\/index\.html$/.test(location.pathname)
  const embedded = app && params.has('embedded') && self !== top
  root.classList.toggle('embedded', embedded)
  const tech = one('#tech')
  if (tech && (!app || fromSource || embedded)) tech.hidden = true
  if (!app || fromSource) {
    const home = one('#home')
    if (root.dataset.site === 'offline') {
      home.textContent = '示例文件'
      home.href = '#faq-samples'
    } else {
      home.textContent = '项目介绍 ↗'
      home.href = fromSource ? '../../../website/index.html' : '../index.html'
    }
  }

  const night = matchMedia('(prefers-color-scheme: dark)')
  let preference
  try {
    preference = localStorage.getItem('datasail:guide:theme')
    if (!preference && app) preference = localStorage.getItem('datasail:pref:theme')
  } catch { /* 离线模式可以禁用本地存储 */ }
  function applyTheme() {
    const dark = preference === 'dark' || (preference !== 'light' && night.matches)
    root.dataset.theme = dark ? 'dark' : 'light'
    const label = dark ? '切换到浅色' : '切换到深色'
    one('#theme').setAttribute('aria-label', label)
    one('#theme').title = label
  }
  one('#theme').onclick = () => {
    preference = root.dataset.theme === 'dark' ? 'light' : 'dark'
    applyTheme()
    try { localStorage.setItem('datasail:guide:theme', preference) } catch { /* 本页生效 */ }
  }
  night.addEventListener('change', applyTheme)
  applyTheme()

  const menu = one('#menu')
  const chapters = one('#chapters')
  const content = one('#content')
  const panel = one('#outline-list')
  const pages = all('article')
  const links = all('#chapters a')
  const address = new Map()
  const entries = []
  const sectionsOf = page => all(':scope > section', page)
  const clean = el => el.textContent.trim().replace(/\s+/g, ' ')
  for (const page of pages) {
    const title = clean(one('h1', page))
    const label = clean(links.find(link => link.hash === '#' + page.id))
    address.set(page.id, page)
    entries.push({ id: page.id, title, text: clean(one('.lead', page)), label })
    for (const section of sectionsOf(page)) {
      address.set(section.id, page)
      const name = clean(one('h2', section))
      const text = all('p, li, tr, h3, pre', section).map(el =>
        el.tagName === 'TR' ? Array.from(el.cells, clean).join(' · ') : clean(el)
      ).join(' ')
      entries.push({ id: section.id, title: label + ' · ' + name, text, label })
    }
  }

  function toggleMenu(show) {
    menu.setAttribute('aria-expanded', String(show))
    menu.setAttribute('aria-label', show ? '关闭目录' : '展开目录')
    chapters.classList.toggle('open', show)
    content.inert = show
    one('#veil').hidden = !show
    if (show) one('a[aria-current]', chapters)?.focus()
  }
  menu.onclick = () => toggleMenu(!chapters.classList.contains('open'))
  one('#veil').onclick = () => toggleMenu(false)
  matchMedia('(max-width: 860px)').addEventListener('change', () => toggleMenu(false))
  let current
  let sections = []
  function updateOutline() {
    const top = one('.bar').getBoundingClientRect().bottom + 50
    let index = sections.findLastIndex(section => section.getBoundingClientRect().top <= top)
    if (scrollY + innerHeight >= root.scrollHeight - 4) index = sections.length - 1
    all('a', panel).forEach((link, n) => {
      if (n === Math.max(0, index)) link.setAttribute('aria-current', 'location')
      else link.removeAttribute('aria-current')
    })
  }
  function moveTop() {
    scrollTo(0, 0)
    content.focus({ preventScroll: true })
  }
  function render() {
    toggleMenu(false)
    const id = location.hash.slice(1)
    const page = address.get(id) || pages[0]
    if (page !== current) {
      current = page
      const n = pages.indexOf(page)
      for (const article of pages) article.hidden = page !== article
      for (const link of links) link.removeAttribute('aria-current')
      const active = links.findIndex(link => link.hash === '#' + page.id)
      const link = links[active]
      link.setAttribute('aria-current', 'page')
      const rect = link.getBoundingClientRect()
      if (rect.bottom > innerHeight - 20 || rect.top < 80) {
        chapters.scrollTop += rect.top - innerHeight / 2
      }
      one('#crumb').replaceChildren(clean(one('h2', link.parentNode)), make('span', clean(link)))
      document.title = clean(one('h1', page)) + ' · DataSail 图文指南'
      sections = sectionsOf(page)
      panel.replaceChildren(...sections.map(section => {
        const anchor = make('a', clean(one('h2', section)))
        anchor.href = '#' + section.id
        return anchor
      }))
      const neighbors = one('#adjacent')
      neighbors.replaceChildren()
      for (const [i, rel, name] of [[n - 1, 'prev', '← 上一章'], [n + 1, 'next', '下一章 →']]) {
        if (!pages[i]) continue
        const neighbor = make('a')
        neighbor.rel = rel
        neighbor.href = '#' + pages[i].id
        neighbor.append(make('span', name), clean(links[i]))
        neighbors.append(neighbor)
      }
    }
    if (address.has(id) && id !== page.id) {
      document.getElementById(id).scrollIntoView({ block: 'start' })
    } else moveTop()
    updateOutline()
  }
  window.addEventListener('hashchange', render)
  let scheduled = false
  window.addEventListener('scroll', () => {
    if (!scheduled) requestAnimationFrame(() => { updateOutline(); scheduled = false })
    scheduled = true
  }, { passive: true })
  document.addEventListener('click', e => {
    const anchor = e.target.closest('a[href^="#"]')
    if (!anchor || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return
    if (anchor.hash === '#content') {
      e.preventDefault()
      toggleMenu(false)
      moveTop()
    } else if (anchor.hash === location.hash) {
      e.preventDefault()
      render()
    }
  })

  const search = one('#search')
  const query = one('#query')
  const options = one('#options')
  const lightbox = one('#lightbox')
  const viewer = one('img', lightbox)
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'
  one('#search-open kbd').textContent = shortcut
  let selected = 0
  function selectResult(index, scroll = true) {
    const items = all('a', options)
    if (!items.length) return
    selected = (index + items.length) % items.length
    items.forEach((item, i) => item.classList.toggle('selected', selected === i))
    if (scroll) items[selected].scrollIntoView({ block: 'nearest' })
  }
  function markText(node, text, words) {
    const offset = words.map(w => text.toLowerCase().indexOf(w)).filter(i => i >= 0).sort((a, b) => a - b)[0]
    if (offset == null) { node.textContent = text; return }
    const len = words.find(w => text.toLowerCase().indexOf(w) === offset).length
    const start = node.tagName === 'SPAN' ? Math.max(0, offset - 13) : 0
    node.append((start ? '…' : '') + text.slice(start, offset), make('mark', text.slice(offset, offset + len)), text.slice(offset + len))
  }
  function find() {
    const words = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
    const hits = words.length ? entries.map(entry => {
      const title = entry.title.toLowerCase()
      const text = (title + ' ' + entry.label + ' ' + entry.text).toLowerCase()
      if (!words.every(w => text.includes(w))) return null
      const score = words.reduce((sum, w) => sum + (title.includes(w) ? 2 : 0) + (entry.label.includes(w) ? 1 : 0), 0)
      return { ...entry, score }
    }).filter(Boolean).sort((a, b) => b.score - a.score).slice(0, 24)
      : entries.filter(entry => ['quickstart', 'batch', 'errors', 'editor', 'replace', 'publish', 'monitor'].includes(entry.id))
    options.replaceChildren()
    if (!hits.length) options.append(make('p', '没有匹配的章节。试试「原表」「销量」或「发布」。'))
    hits.forEach(hit => {
      const item = make('a')
      item.href = '#' + hit.id
      const title = make('strong')
      const snippet = make('span')
      markText(title, hit.title, words)
      markText(snippet, hit.text, words)
      item.append(title, snippet)
      item.onclick = () => search.close()
      options.append(item)
    })
    options.scrollTop = 0
    selectResult(0, false)
  }
  query.addEventListener('input', find)
  function openSearch() {
    if (search.open || lightbox.open) return
    toggleMenu(false)
    search.showModal()
    query.value = ''
    find()
    query.focus()
  }
  query.onkeydown = e => {
    if (e.isComposing) return
    if (e.key === 'Escape') {
      e.preventDefault()
      search.close()
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      selectResult(selected + (e.key === 'ArrowDown' ? 1 : -1))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      one('a.selected', options)?.click()
    }
  }
  one('#search-open').onclick = openSearch
  window.addEventListener('keydown', e => {
    if (e.isComposing || e.defaultPrevented) return
    if (e.key === 'Escape' && chapters.classList.contains('open')) {
      toggleMenu(false)
      menu.focus()
      return
    }
    if (((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') ||
        (e.key === '/' && !e.target.closest('input, textarea, [contenteditable]'))) {
      e.preventDefault()
      openSearch()
    }
  })

  for (const dialog of [lightbox, search]) dialog.onclick = event => {
    const rect = dialog.getBoundingClientRect()
    if (event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)) dialog.close()
  }
  for (const img of all('figure img')) {
    const trigger = make('button')
    trigger.type = 'button'
    trigger.setAttribute('aria-label', '放大查看' + img.alt)
    trigger.setAttribute('aria-haspopup', 'dialog')
    const icon = make('span')
    icon.className = 'zoom'
    icon.innerHTML = '<svg aria-hidden="true"><use href="#i-zoom"/></svg>'
    img.replaceWith(trigger)
    trigger.append(img, icon)
    trigger.onclick = () => {
      one('p', lightbox).textContent = img.alt
      viewer.classList.remove('zoomed')
      viewer.src = img.src
      viewer.alt = img.alt
      lightbox.showModal()
    }
  }
  viewer.onclick = () => viewer.classList.toggle('zoomed')
  if (navigator.clipboard) {
    for (const pre of all('pre')) {
      const container = make('div')
      container.className = 'source-code'
      const copy = make('button', '复制')
      pre.replaceWith(container)
      container.append(pre, copy)
      copy.onclick = async () => {
        try {
          await navigator.clipboard.writeText(pre.textContent)
          copy.textContent = '已复制'
        } catch {
          const range = document.createRange()
          range.selectNodeContents(pre)
          getSelection().removeAllRanges()
          getSelection().addRange(range)
          copy.textContent = '请手动复制'
        }
        setTimeout(() => { copy.textContent = '复制' }, 2000)
      }
    }
  }
  // 分步图解和本地练习均使用公开的四份示例订单。
  const walkthrough = one('.walkthrough')
  const steps = all('[data-step]', walkthrough)
  const bar = make('div')
  bar.className = 'steps'
  bar.setAttribute('role', 'group')
  bar.setAttribute('aria-label', '入门步骤')
  const pager = make('div')
  pager.className = 'pager'
  const previous = make('button', '← 上一步')
  const next = make('button', '下一步 →')
  const progress = make('span')
  progress.setAttribute('aria-live', 'polite')
  pager.append(previous, progress, next)
  let active = 0
  function showStep(index) {
    active = index
    steps.forEach((step, i) => {
      step.hidden = i !== active
      bar.children[i].setAttribute('aria-pressed', String(!step.hidden))
    })
    progress.textContent = (active + 1) + ' / ' + steps.length
    previous.disabled = !active
    next.textContent = active === steps.length - 1 ? '核对销售额 →' : '下一步 →'
  }
  steps.forEach((step, i) => {
    const button = make('button')
    button.append(make('span', i + 1), step.dataset.step)
    button.onclick = () => showStep(i)
    bar.append(button)
  })
  previous.onclick = () => {
    showStep(active - 1)
    bar.scrollIntoView({ block: 'start' })
  }
  next.onclick = () => {
    if (active === steps.length - 1) location.hash = 'first-result'
    else {
      showStep(active + 1)
      bar.scrollIntoView({ block: 'start' })
    }
  }
  walkthrough.prepend(bar)
  walkthrough.append(pager)
  showStep(0)
  const qty = one('#qty')
  const money = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
  function calculate() {
    const n = qty.valueAsNumber
    const valid = qty.validity.valid && Number.isSafeInteger(n)
    qty.setAttribute('aria-invalid', String(!valid))
    one('#subtotal').textContent = valid ? money.format(n * 3.5) + ' 元' : '填写 0 至 99999 的整数'
    one('#apple').textContent = valid ? '¥' + money.format(420 + n * 3.5) : '—'
    one('#total').textContent = valid ? '¥' + money.format(880 + n * 3.5) : '—'
  }
  qty.oninput = calculate
  one('#reset-qty').onclick = () => { qty.value = '60'; calculate() }
  function choose(selector, callback) {
    const buttons = all(selector)
    buttons.forEach(btn => {
      btn.onclick = () => {
        buttons.forEach(item => item.setAttribute('aria-pressed', String(item === btn)))
        callback(btn.dataset)
      }
    })
  }
  choose('[data-scope]', ({ scope }) => {
    const same = scope === 'same'
    one('#scope-count').textContent = same ? '2 处' : '3 处'
    one('#orange').textContent = same ? '待确认' : '3.5'
    one('#orange').closest('tr').classList.toggle('problem', !same)
    one('#scope-note').textContent = same ? '两笔苹果会改成 3.5 元，甜橙保持待确认。' : '甜橙也会变成 3.5 元。要保留这笔待确认的价格，请限定原值。'
  })
  choose('[data-view]', ({ view }) => {
    const sorted = view === 'sorted'
    const body = one('#trace-lab tbody')
    const key = row => sorted ? Number(row.dataset.qty) : Number(row.cells[3].textContent.slice(1))
    const rows = all('tr', body).sort((a, b) => key(a) - key(b))
    rows.forEach((row, i) => { row.cells[0].textContent = String(i + 1) })
    body.replaceChildren(...rows)
    one('#trace-note').textContent = sorted ? '计算的第 1 条输入来自 C4。120 除以 0 时，这一步会停下来。' : '南山店苹果是第 3 笔，表头在第 1 行，因此它的销量在 C4。'
  })
  const nodes = [
    ['表格中的 4 笔订单。', '品名 → 商品，件数 → 销量，成交价 → 单价。C4 修正为 60。', '4 笔订单，销量依次为 120、80、60、150 件。'],
    ['4 笔订单，每笔包含商品、销量和单价。', '销售额 = 销量 × 单价', '4 笔订单，销售额依次为 420、160、210、300 元。'],
    ['4 笔带销售额的订单。', '按商品分组，对每组销售额求和。', '2 行汇总，苹果 630 元、香蕉 460 元。'],
    ['2 行商品汇总。', '返回商品和销售额。', '试运行的结果表，可下载为 CSV。'],
  ]
  choose('[data-node]', ({ node }) => {
    const [input, rule, output] = nodes[Number(node)]
    one('#node-in').textContent = input
    one('#node-rule').textContent = rule
    one('#node-out').textContent = output
  })
  root.classList.add('ready')
  render()
})()
