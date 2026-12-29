// 使用与 store-inventory.csv 相同的虚构数据，解压后通过 file:// 打开也能使用。
(() => {
  const sample = [
    ['湖滨店', 'A001', '苹果', 12],
    ['湖滨店', 'B002', '香蕉', 26],
    ['湖滨店', 'C003', '甜橙', 8],
    ['南山店', 'A001', '苹果', 20],
    ['南山店', 'B002', '香蕉', 5],
    ['南山店', 'C003', '甜橙', 30],
  ]
  const header = ['门店', 'SKU', '商品', '当前库存', '补货线', '补货量']
  const root = document.querySelector('[data-stock-lab]')
  if (!root) return
  root.innerHTML = `
    <div class="stock-summary">
      <strong>补货清单</strong>
      <div role="group" aria-label="按门店筛选">
        <button type="button" data-store="" aria-pressed="true">全部</button>
        <button type="button" data-store="湖滨店" aria-pressed="false">湖滨店</button>
        <button type="button" data-store="南山店" aria-pressed="false">南山店</button>
      </div>
    </div>
    <div class="stock-range">
      <label for="stock-line">补货线 <b>20</b></label>
      <input type="range" min="1" max="40" value="20" step="1" id="stock-line">
      <button type="button" data-stock-reset>重置</button>
    </div>
    <div class="stock-list" role="table" aria-label="按补货量降序">
      <div class="stock-row stock-header" role="row">
        <span role="columnheader">门店</span><span role="columnheader">商品</span>
        <span role="columnheader">库存</span><span class="stock-legend" role="columnheader">现存量 <i></i> 缺口</span>
        <span role="columnheader">补货量</span>
      </div>
      <div role="rowgroup" data-stock-body></div>
    </div>
    <div class="stock-actions">
      <span role="status" aria-live="polite" aria-atomic="true"></span>
      <button data-stock-save type="button">导出补货单 ↓</button>
    </div>`
  const range = root.querySelector('input')
  const buttons = root.querySelectorAll('[data-store]')
  const body = root.querySelector('[data-stock-body]')
  const reset = root.querySelector('[data-stock-reset]')
  const download = root.querySelector('[data-stock-save]')
  let store = ''
  let order = []
  // 同一商品跨门店分开计算。保留库存足够的行供比较，导出只取需要补货的行。
  const items = sample.map(([shop, sku, product, qty]) => {
    const el = document.createElement('div')
    el.className = 'stock-row'
    el.setAttribute('role', 'row')
    el.innerHTML = `<span role="cell">${shop}</span><span role="cell">${product}</span><span role="cell">${qty}</span>
      <span role="cell" class="stock-meter" aria-hidden="true"><i></i></span><b role="cell"></b>`
    el.style.setProperty('--qty', (100 * qty / 40) + '%')
    return { shop, sku, product, qty, el }
  }).sort((a, b) => a.qty - b.qty)
  body.append(...items.map(item => item.el))

  function update() {
    const threshold = range.valueAsNumber
    range.setAttribute('aria-valuetext', threshold + ' 件')
    root.style.setProperty('--target', (100 * threshold / 40) + '%')
    root.querySelector('label b').textContent = threshold
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.store === store))
    let total = 0
    order = []
    for (const { shop, sku, product, qty, el } of items) {
      el.hidden = !!store && store !== shop
      if (el.hidden) continue
      const gap = Math.max(threshold - qty, 0)
      el.classList.toggle('stock-enough', gap === 0)
      el.querySelector('b').textContent = gap ? '+' + gap : '充足'
      if (!gap) continue
      total += gap
      order.push([shop, sku, product, qty, threshold, gap])
    }
    root.querySelector('[role="status"]').textContent = total
      ? `${order.length} 行待补货 · 共 ${total} 件` : '库存充足，无需补货'
    download.disabled = !total
  }
  range.addEventListener('input', update)
  for (const button of buttons) button.addEventListener('click', () => {
    store = button.dataset.store
    update()
  })
  reset.addEventListener('click', () => {
    store = ''
    range.value = '20'
    update()
  })
  download.addEventListener('click', () => {
    if (!order.length) return
    const csv = [header, ...order].map(row => row.join(',')).join('\r\n')
    const href = URL.createObjectURL(new Blob(['\uFEFF', csv, '\r\n'], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = href
    link.download = `补货单-${store || '全部门店'}-补货线${range.value}.csv`
    document.body.append(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(href), 2000)
  })
  update()
  root.hidden = false
})()
