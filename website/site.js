(() => {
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
  const steps = [...document.querySelectorAll('[data-step]')]
  const scene = document.getElementById('scene')
  const caption = document.getElementById('caption')
  const original = document.getElementById('original')
  const viewer = document.getElementById('viewer')
  const modified = e => e.metaKey || e.ctrlKey || e.altKey || e.shiftKey
  for (const step of steps) {
    step.addEventListener('click', e => {
      if (modified(e)) return
      e.preventDefault()
      for (const other of steps) other.removeAttribute('aria-current')
      step.setAttribute('aria-current', 'step')
      scene.src = step.href
      scene.alt = step.querySelector('small').textContent
      scene.closest('a').href = step.href
      original.href = step.href
      caption.textContent = '0' + step.dataset.step + ' / 05　' + step.querySelector('strong').textContent
    })
  }
  if (typeof viewer.showModal === 'function') {
    for (const link of document.querySelectorAll('.zoom')) {
      link.addEventListener('click', e => {
        if (modified(e)) return
        e.preventDefault()
        const image = viewer.querySelector('img')
        image.src = link.href
        image.alt = link.querySelector('img').alt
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
