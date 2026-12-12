(() => {
  const status = document.getElementById('editorStatus')
  const refresh = document.getElementById('editorRefresh')
  const frame = document.getElementById('editorFrame')
  let pending = false

  async function checkEditor() {
    if (pending) return
    pending = true
    let message = 'editor.proxyUnavailable'
    try {
      const response = await fetch(status.dataset.statusUrl, { cache: 'no-store', redirect: 'manual' })
      if (response.status === 401 || response.type === 'opaqueredirect') {
        window.location.assign(status.dataset.loginUrl)
        return
      }
      const data = await response.json()
      if (response.ok && data.state === 'ready') {
        message = 'editor.ready'
      } else if (data.state === 'proxy_missing') {
        message = 'editor.proxyMissing'
      } else if (data.state === 'editor_unavailable') {
        message = 'editor.stopped'
      }
    } catch (_error) {
      // Service and proxy errors can also arrive as non-JSON responses.
    } finally {
      pending = false
      const ready = message === 'editor.ready'
      if (ready && !frame.hasAttribute('src')) {
        frame.src = new URL('./', new URL(status.dataset.statusUrl, location.href)).href
      } else if (!ready) {
        frame.removeAttribute('src')
      }
      frame.hidden = !ready
      status.dataset.i18n = message
      status.textContent = window.I18N.t(message)
    }
  }

  refresh.addEventListener('click', checkEditor)
  checkEditor()
  setInterval(checkEditor, 10000)
})()
