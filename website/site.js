(() => {
  const byId = id => document.getElementById(id)
  const modified = e => e.metaKey || e.ctrlKey || e.altKey || e.shiftKey
  const menu = byId('menu')
  const nav = byId('navigation')
  menu.hidden = false
  function setMenu(open) {
    menu.setAttribute('aria-expanded', String(open))
    nav.classList.toggle('expanded', open)
    if (open) nav.querySelector('a').focus()
  }
  menu.addEventListener('click', () => setMenu(!nav.classList.contains('expanded')))
  document.addEventListener('click', event => {
    if (nav.classList.contains('expanded') && !menu.contains(event.target)) setMenu(false)
  })
  document.addEventListener('focusin', event => {
    if (nav.classList.contains('expanded') && !nav.contains(event.target) && !menu.contains(event.target)) {
      setMenu(false)
    }
  })
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && nav.classList.contains('expanded')) {
      setMenu(false)
      menu.focus()
    }
  })

  // Mirror examples/quickstart/store-orders*.csv here so the demo works over file://.
  // The first day starts after C4 is corrected. All currency calculations use cents.
  const examples = [
    {
      name: '首日', column: 'C',
      orders: [['湖滨店', '苹果', 120, 350], ['湖滨店', '香蕉', 80, 200],
               ['南山店', '苹果', 60, 350], ['南山店', '香蕉', 150, 200]]
    },
    {
      name: '次日', column: 'D',
      orders: [['湖滨店', '苹果', 135, 350], ['湖滨店', '香蕉', 95, 200],
               ['南山店', '苹果', 65, 350], ['南山店', '香蕉', 142, 200],
               ['南山店', '甜橙', 22, 400]]
    }
  ]
  const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
  const money = cents => cents == null ? '—' : '¥' + number.format(cents / 100)
  const motion = window.matchMedia('(prefers-reduced-motion: no-preference)')
  const demo = byId('demo')
  const tableBody = demo.querySelector('tbody')
  const clear = demo.querySelector('[data-clear]')
  const download = demo.querySelector('[data-export]')
  const fix = demo.querySelector('[data-fix]')
  const error = byId('demo-error')
  const formula = byId('calculation')
  const quantities = examples.map(day => day.orders.map(order => String(order[2])))
  let day = 0
  let selected = ''
  let rows = []
  let groups = []
  let current
  let announceTimer

  function displayAmount(element, cents) {
    const next = money(cents)
    if (element.textContent === next) return
    if (element.textContent && motion.matches && element.animate) {
      element.animate([{ color: '#1262e7', transform: 'translateY(2px)' }, {}], { duration: 280, easing: 'ease-out' })
    }
    element.textContent = next
  }

  function createRow([shop, product, , price], index) {
    const tr = byId('order').content.firstElementChild.cloneNode(true)
    const input = tr.querySelector('input')
    const cell = examples[day].column + (index + 2)
    const label = cell + ' ' + shop + product + '销量'
    const row = { tr, cell, product, price, input, amount: tr.querySelector('.amount') }
    tr.querySelector('.coord').textContent = cell
    tr.querySelector('.fruit').textContent = product
    for (const el of tr.querySelectorAll('.shop')) el.textContent = shop
    for (const el of tr.querySelectorAll('.price')) el.textContent = money(price)
    input.dataset.cell = cell
    input.value = quantities[day][index]
    input.setAttribute('aria-label', label)
    if (cell === 'C4') input.placeholder = '待确认'
    function edit() {
      quantities[day][index] = input.value
      current = row
      update()
    }
    input.addEventListener('input', edit)
    input.addEventListener('focus', () => {
      current = row
      update()
      input.select()
    })
    for (const button of tr.querySelectorAll('[data-stepper]')) {
      const step = Number(button.dataset.stepper)
      button.setAttribute('aria-label', (step < 0 ? '减少' : '增加') + label)
      button.addEventListener('click', () => {
        if (!input.validity.valid) {
          input.focus()
          return
        }
        input.value = String(Math.min(Number(input.max), Math.max(0, input.valueAsNumber + step)))
        edit()
      })
    }
    tableBody.append(tr)
    return row
  }

  function createGroup(product) {
    const segment = document.createElement('span')
    const button = document.createElement('button')
    button.type = 'button'
    button.dataset.product = product
    const value = document.createElement('strong')
    button.append(product, value)
    button.addEventListener('click', () => {
      selected = selected === product ? '' : product
      if (selected) current = rows.find(row => row.product === selected)
      update()
    })
    demo.querySelector('.products').append(button)
    demo.querySelector('.distribution').append(segment)
    return { product, button, value, segment, orders: rows.filter(row => row.product === product) }
  }

  function update() {
    const visible = rows.filter(row => !selected || selected === row.product)
    const orderTitle = (selected || examples[day].name) + ' · ' + visible.length + ' 笔订单'
    byId('order-title').textContent = orderTitle
    clear.hidden = !selected
    for (const row of rows) {
      const { input, tr } = row
      tr.hidden = !visible.includes(row)
      tr.classList.toggle('current', row === current)
      const valid = input.validity.valid
      input.setAttribute('aria-invalid', String(!valid))
      row.cents = valid ? input.valueAsNumber * row.price : null
      displayAmount(row.amount, row.cents)
      for (const button of tr.querySelectorAll('[data-stepper]')) {
        button.disabled = !valid || (button.dataset.stepper === '1'
          ? input.valueAsNumber >= Number(input.max) : input.valueAsNumber <= 0)
      }
    }
    const invalid = rows.find(row => row.cents === null)
    const total = invalid ? null : rows.reduce((sum, row) => sum + row.cents, 0)
    displayAmount(byId('total'), total)
    download.disabled = !!invalid
    for (const group of groups) {
      const { product, button, value, segment, orders } = group
      group.cents = orders.some(row => row.cents === null) ? null : orders.reduce((sum, row) => sum + row.cents, 0)
      button.setAttribute('aria-pressed', String(product === selected))
      button.setAttribute('aria-label', product + ' ' + money(group.cents) + (product === selected ? '，显示全部订单' : '，查看明细'))
      button.disabled = !!invalid && product !== selected
      displayAmount(value, group.cents)
      segment.style.width = (total ? group.cents / total * 100 : 0) + '%'
      segment.classList.toggle('dim', !!selected && product !== selected)
    }
    formula.hidden = !!invalid
    error.hidden = !invalid
    fix.hidden = invalid?.cell !== 'C4'
    if (invalid) {
      const pending = invalid.cell === 'C4' && !invalid.input.value && !invalid.input.validity.badInput
      error.textContent = invalid.cell + (pending ? ' 件数待确认' : ' 销量须为 0 到 9999 的整数')
    } else {
      error.textContent = ''
      const group = groups.find(item => item.product === selected)
      formula.textContent = group && visible.length > 1
        ? visible.map(row => money(row.cents)).join(' + ') + ' = ' + money(group.cents)
        : current.cell + '　' + current.input.valueAsNumber + ' × ' + money(current.price) + ' = ' + money(current.cents)
    }
    clearTimeout(announceTimer)
    if (!invalid && !demo.hidden) announceTimer = setTimeout(() => {
      byId('demo-update').textContent = orderTitle + '，' + formula.textContent + '，全天合计 ' + money(total)
    }, 350)
  }

  function showDay(index) {
    day = index
    selected = ''
    for (const button of demo.querySelectorAll('[data-day]')) {
      button.setAttribute('aria-pressed', String(Number(button.dataset.day) === day))
    }
    tableBody.replaceChildren()
    demo.querySelector('.products').replaceChildren()
    demo.querySelector('.distribution').replaceChildren()
    rows = examples[day].orders.map(createRow)
    current = rows[2]
    groups = [...new Set(rows.map(row => row.product))].map(createGroup)
    update()
  }

  for (const button of demo.querySelectorAll('[data-day]')) {
    button.addEventListener('click', () => showDay(Number(button.dataset.day)))
  }
  clear.addEventListener('click', () => {
    const group = groups.find(item => item.product === selected)
    selected = ''
    update()
    if (group.button.disabled) rows.find(row => row.cents === null).input.focus()
    else group.button.focus()
  })
  demo.querySelector('[data-reset]').addEventListener('click', () => {
    quantities[day] = examples[day].orders.map(order => String(order[2]))
    showDay(day)
  })
  fix.addEventListener('click', () => {
    const input = rows.find(row => row.cell === 'C4').input
    input.value = String(examples[0].orders[2][2])
    input.dispatchEvent(new Event('input'))
    input.focus()
  })
  download.addEventListener('click', () => {
    if (groups.some(group => group.cents === null)) return
    const csv = ['商品,总销售额', ...groups.map(group => group.product + ',' + group.cents / 100)]
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob(['\uFEFF' + csv.join('\r\n')], { type: 'text/csv;charset=utf-8' }))
    link.download = 'DataSail-' + examples[day].name + '销售汇总.csv'
    document.body.append(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  })
  for (const link of document.querySelectorAll('[data-show-error],[data-next-day]')) {
    link.addEventListener('click', event => {
      if (modified(event)) return
      event.preventDefault()
      const pending = link.hasAttribute('data-show-error')
      if (pending) quantities[0][2] = ''
      showDay(pending ? 0 : 1)
      const target = pending ? current.input : demo.querySelector('[data-day="1"]')
      target.focus({ preventScroll: true })
      demo.scrollIntoView({ block: 'center' })
    })
    link.hidden = false
  }
  showDay(0)
  demo.hidden = false

  const players = [...document.querySelectorAll('.player video')]
  for (const player of players) {
    const watch = player.parentElement.querySelector('.watch')
    player.controls = false
    watch.hidden = false
    player.addEventListener('play', () => {
      for (const other of players) if (player !== other) other.pause()
    })
    watch.addEventListener('click', async () => {
      player.controls = true
      watch.hidden = true
      try {
        await player.play()
        player.focus()
      } catch {
        player.controls = false
        watch.hidden = false
        watch.textContent = '查看动图 ↗'
        watch.onclick = () => { window.location.href = watch.dataset.gif }
      }
    }, { once: true })
  }
  const lab = byId('stock-example')
  const recording = byId('stock-video')
  if (!lab.hidden) {
    const swap = byId('stock-switch')
    const buttons = swap.querySelectorAll('button')
    swap.hidden = false
    recording.hidden = true
    for (const button of buttons) {
      button.addEventListener('click', () => {
        const video = button.getAttribute('aria-controls') === recording.id
        for (const option of buttons) option.setAttribute('aria-pressed', String(option === button))
        lab.hidden = video
        recording.hidden = !video
        const player = recording.querySelector('video')
        if (!video) {
          player.pause()
        } else if (!player.controls) {
          recording.querySelector('.watch').click()
        } else {
          player.play().catch(() => { player.controls = true })
        }
      })
    }
  }
  const steps = [...document.querySelectorAll('[data-step]')]
  const scene = document.getElementById('scene')
  const caption = document.getElementById('caption')
  const original = document.getElementById('original')
  const viewer = document.getElementById('viewer')
  const stage = byId('stage')
  const film = document.querySelector('#screenshots .film')
  for (const [index, step] of steps.entries()) {
    step.addEventListener('click', event => {
      if (modified(event)) return
      event.preventDefault()
      for (const other of steps) other.removeAttribute('aria-current')
      step.setAttribute('aria-current', 'step')
      film.hidden = index !== 0
      stage.hidden = index === 0
      if (index === 0) return
      film.querySelector('video').pause()
      scene.src = step.href
      scene.alt = step.dataset.alt
      scene.closest('a').href = step.href
      original.href = step.href
      byId('position').textContent = '0' + index + ' / 05'
      caption.textContent = step.querySelector('strong').textContent
    })
    step.addEventListener('keydown', event => {
      if (modified(event) || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return
      event.preventDefault()
      const direction = ['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1
      const next = steps[(index + direction + steps.length) % steps.length]
      next.focus()
      next.click()
    })
  }
  if (typeof viewer.showModal === 'function') {
    for (const link of document.querySelectorAll('.zoom')) {
      link.addEventListener('click', e => {
        if (modified(e)) return
        e.preventDefault()
        const image = viewer.querySelector('img')
        image.src = link.href
        image.alt = link.dataset.caption || link.querySelector('img')?.alt || link.textContent.trim()
        document.getElementById('description').textContent = image.alt
        viewer.showModal()
      })
    }
    viewer.querySelector('button').addEventListener('click', () => viewer.close())
    viewer.addEventListener('click', e => {
      if (e.target === viewer) viewer.close()
    })
  }

  const copy = document.getElementById('copy')
  const commands = document.getElementById('commands')
  copy.hidden = false
  let reset
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(commands.textContent)
      copy.textContent = '已复制'
    } catch {
      // Local files and non-secure origins may not have clipboard access.
      const range = document.createRange()
      range.selectNodeContents(commands)
      const selection = window.getSelection()
      selection.removeAllRanges()
      selection.addRange(range)
      copy.textContent = '已选中，请手动复制'
    }
    clearTimeout(reset)
    reset = setTimeout(() => { copy.textContent = '复制命令' }, 2600)
  })
})()
