let authRedirectPending = false
const authMode = document.querySelector('meta[name="auth-mode"]')?.content || 'basic'

async function apiFetch(resource, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const headers = new Headers(options.headers || {})
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || ''
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && csrfToken) {
    headers.set('X-CSRF-Token', csrfToken)
  }
  const response = await window['fetch'](resource, {
    ...options,
    headers,
    credentials: options.credentials || 'same-origin'
  })
  if (response.status === 401 && authMode === 'session' &&
      !authRedirectPending && window.location.pathname !== '/login') {
    authRedirectPending = true
    window.location.assign('/login')
  }
  return response
}

function configBoolean(value, defaultValue) {
  if (typeof value === 'boolean') return value
  if (typeof value === 'number') return value !== 0
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase()
    if (['yes', 'true', 't', '1'].includes(normalized)) return true
    if (['no', 'false', 'f', '0'].includes(normalized)) return false
  }
  return defaultValue
}

const logoutButton = document.getElementById('logoutButton')
if (logoutButton) {
  logoutButton.addEventListener('click', async () => {
    try {
      const response = await apiFetch('/api/logout', { method: 'POST' })
      if (response.ok) window.location.assign('/login')
    } catch (error) {
      console.error('Unable to log out', error)
    }
  })
}

const uploadForm = document.getElementById('uploadForm')
const fileInput = document.getElementById('fileInput')
const passwordInput = document.getElementById('passwordInput')
const jobsList = document.getElementById('jobs')
const logEl = document.getElementById('log')
const statusEl = document.getElementById('status')
const jobDetailEl = document.getElementById('jobDetail')
const statsEl = document.getElementById('stats')
const logSectionEl = document.getElementById('log-section')
const statsSectionEl = document.getElementById('stats-section')
const detailSectionEl = document.getElementById('detail-section')
const expertToggleEl = document.getElementById('expertToggle')
const expertPanelEl = document.getElementById('expertPanel')
const rollbackDialog = document.getElementById('rollbackDialog')
const backupSelect = document.getElementById('backupSelect')
const rollbackStatusEl = document.getElementById('rollbackStatus')
const logLevelFilterEl = document.getElementById('logLevelFilter')
const servicesListEl = document.getElementById('servicesList')

function updateExpertToggleVisibility(stats) {
  if (!expertToggleEl) return
  const hasCompleteness = !!(
    stats && typeof stats === 'object' && Object.keys(stats).some((k) => k.endsWith('completeness_report.json'))
  )
  expertToggleEl.style.display = hasCompleteness ? '' : 'none'
  if (!hasCompleteness) {
    expertToggleEl.checked = false
    localStorage.setItem(EXPERT_TOGGLE_KEY, 'false')
    applyExpertToggle()
  }
}

let currentJobId = null
let currentJobData = null
let currentPackageTask = null
let currentPackageOperationError = null
let currentPackageOperationErrorHasPrefix = false
let currentReportData = null
let currentReportError = null
const deployingJobIds = new Set()
const restartingServices = new Set()
const serviceActionsPending = new Set()
const serviceActionResults = new Map()
const editorService = 'knxoh-editor.service'
let editorPollTimeout
let editorInstallRequestedUntil = 0
let editorRuntimeRefreshUntil = 0
const serviceJournalDialog = document.getElementById('serviceJournalDialog')
const serviceJournalContent = document.getElementById('serviceJournalContent')
const serviceJournalStatus = document.getElementById('serviceJournalStatus')
let journalService = null
let journalRequest = 0
let jobsRefreshGeneration = 0
let lastRunningCount = -1
let logLevelFilter = 'all'  // all, debug, info, warning, error
let allLogEntries = []  // store all entries for filtering
let eventSource = null  // track active event stream
let currentStatsData = null  // store current statistics for consistent display
let statsUpdateInProgress = false  // prevent race conditions
let autoStructureJobId = null  // track auto-loaded structure
const EXPERT_TOGGLE_KEY = 'showExpertCompleteness'

function localizedJobStatus(status) {
  const key = `job.status.${String(status || '').toLowerCase()}`
  return window.I18N.catalogs[window.I18N.getLanguage()][key] ? window.I18N.t(key) : status
}

function selectedDateLocale() {
  return window.I18N.getLanguage() === 'de' ? 'de-DE' : 'en-US'
}

function localizedDateTime(value) {
  return new Date(value).toLocaleString(selectedDateLocale())
}

function localizedTime(value) {
  return new Date(value).toLocaleTimeString(selectedDateLocale())
}

function resolveLocalizedParams(params) {
  return Object.fromEntries(Object.entries(params).map(([name, value]) => {
    if (value && typeof value === 'object' && typeof value.i18nKey === 'string') {
      return [name, window.I18N.t(value.i18nKey)]
    }
    return [name, value]
  }))
}

function setLocalizedMessage(element, key, params = {}, className = null) {
  if (!element) return
  delete element.dataset.translatableMessage
  element.dataset.messageKey = key
  element.dataset.messageParams = JSON.stringify(params)
  element.textContent = window.I18N.t(key, resolveLocalizedParams(params))
  if (className) element.className = className
}

function clearLocalizedMessage(element) {
  if (!element) return
  delete element.dataset.messageKey
  delete element.dataset.messageParams
  delete element.dataset.translatableMessage
}

function setTranslatedMessage(element, message) {
  if (!element) return
  clearLocalizedMessage(element)
  element.dataset.translatableMessage = message
  element.textContent = window.I18N.translateMessage(message)
}

function refreshLocalizedMessages() {
  document.querySelectorAll('[data-message-key]').forEach(element => {
    let params = {}
    try {
      params = JSON.parse(element.dataset.messageParams || '{}')
    } catch (_error) {
      params = {}
    }
    element.textContent = window.I18N.t(element.dataset.messageKey, resolveLocalizedParams(params))
  })
  document.querySelectorAll('[data-translatable-message]').forEach(element => {
    element.textContent = window.I18N.translateMessage(element.dataset.translatableMessage)
  })
}

function applyExpertToggle() {
  const enabled = !!(expertToggleEl && expertToggleEl.checked)
  if (expertPanelEl) {
    expertPanelEl.style.display = enabled ? 'block' : 'none'
  }
  if (!enabled) {
    if (expertPanelEl) expertPanelEl.innerHTML = ''
  } else if (currentStatsData) {
    renderExpertPanel(currentStatsData)
  }
}

function renderExpertPanel(stats) {
  if (!expertPanelEl) return
  const reportEntries = Object.entries(stats || {}).filter(
    ([fname]) => fname.endsWith('_report.json') || fname.endsWith('completeness_report.json')
  )
  if (reportEntries.length) {
    const reportButtons = reportEntries
      .map(([fname]) => {
        const escaped = fname.replace(/\\/g, '\\\\')
        return `<div class="expert-report-row">
              <span class="expert-report-name">${escapeHtml(fname)}</span>
              <div class="expert-report-actions">
              <button onclick="showReportDialog('${escaped}')">${window.I18N.t('common.view')}</button>
              <button onclick="downloadReport('${escaped}')">${window.I18N.t('common.download')}</button>
              <button onclick="copyReport('${escaped}')">${window.I18N.t('common.copy')}</button>
              </div>
            </div>`
      })
      .join('')
    expertPanelEl.innerHTML = `
            <div class="expert-panel-header">${window.I18N.t('reports.expertTitle')}</div>
            ${reportButtons}
          `
  } else {
    expertPanelEl.innerHTML = `<div class="muted">${window.I18N.t('reports.none')}</div>`
  }
}

if (expertToggleEl) {
  const stored = localStorage.getItem(EXPERT_TOGGLE_KEY)
  if (stored !== null) {
    expertToggleEl.checked = stored === 'true'
  }
  expertToggleEl.addEventListener('change', () => {
    localStorage.setItem(EXPERT_TOGGLE_KEY, expertToggleEl.checked)
    applyExpertToggle()
    if (expertToggleEl.checked && currentStatsData) {
      renderExpertPanel(currentStatsData)
    }
  })
}
window.renderExpertPanel = renderExpertPanel


applyExpertToggle()

async function refreshJobs() {
  const refreshGeneration = ++jobsRefreshGeneration
  const res = await apiFetch('/api/jobs', { credentials: 'include' })
  const jobs = await res.json()
  if (refreshGeneration !== jobsRefreshGeneration) return
  jobsList.innerHTML = ''
  jobs.forEach(j => {
    const li = document.createElement('div')
    li.className = 'job-item'
    const statusClass = j.status === 'completed' ? 'success' : j.status === 'failed' ? 'error' : 'running'
    li.innerHTML = `
      <span class="job-status ${statusClass}">${escapeHtml(localizedJobStatus(j.status))}</span>
      <span class="job-name">${j.name}</span>
      <span class="job-date">${localizedDateTime(j.created * 1000)}</span>
      <button onclick="showJobDetail('${j.id}')">${window.I18N.t('job.action.details')}</button>
      <button onclick="loadStructureFromJob('${j.id}')">${window.I18N.t('job.action.structure')}</button>
      ${j.status === 'completed' && j.staged ? `<button onclick="showDiff('${j.id}')">${window.I18N.t('job.action.diff')}</button>` : ''}
      ${j.status === 'completed' && j.staged && !j.deployed ? `<button style="background-color: #28a745; color: white;" ${deployingJobIds.has(j.id) ? 'disabled' : ''} onclick="deployJob('${j.id}')">${window.I18N.t(deployingJobIds.has(j.id) ? 'job.processing' : 'job.action.deploy')}</button>` : ''}
      ${j.backups && j.backups.length > 0 ? `<button onclick="showRollbackDialog('${j.id}')">${window.I18N.t('job.action.rollback')}</button>` : ''}
      <button onclick="deleteJob('${j.id}')">${window.I18N.t('job.action.delete')}</button>
    `
    jobsList.appendChild(li)

    // Update the status in the job details view if this job is currently being viewed
    if (currentJobId === j.id) {
      if (currentJobData && currentJobData.id === j.id) {
        currentJobData = { ...currentJobData, ...j }
      }
      const statusBadge = document.querySelector('#jobDetail .badge');
      if (statusBadge) {
        statusBadge.className = `badge ${j.status}`;
        statusBadge.textContent = localizedJobStatus(j.status);
      }
    }
  })
}

function renderJobDetails(job) {
  clearLocalizedMessage(jobDetailEl)
  jobDetailEl.innerHTML = `
    <table class="detail-table">
      <tr><td>${window.I18N.t('job.detail.id')}</td><td><code>${escapeHtml(job.id)}</code></td></tr>
      <tr><td>${window.I18N.t('job.detail.name')}</td><td>${escapeHtml(job.name)}</td></tr>
      <tr><td>${window.I18N.t('job.detail.status')}</td><td><span class="badge ${escapeHtml(job.status)}">${escapeHtml(localizedJobStatus(job.status))}</span></td></tr>
      <tr><td>${window.I18N.t('job.detail.created')}</td><td>${localizedDateTime(job.created * 1000)}</td></tr>
      <tr><td>${window.I18N.t('job.detail.backups')}</td><td>${job.backups.length}</td></tr>
      ${job.backups.length > 0 ? `<tr><td>${window.I18N.t('job.detail.latestBackup')}</td><td>${escapeHtml(job.backups[job.backups.length - 1].name)}</td></tr>` : ''}
    </table>
  `
}

function showJobDetail(jobId) {
  currentJobId = jobId
  currentJobData = null
  detailSectionEl.style.display = 'block'
  logSectionEl.style.display = 'block'
  statsSectionEl.style.display = 'block'
  logLevelFilter = 'all'
  if (logLevelFilterEl) logLevelFilterEl.value = 'all'

  // Show loading state initially
  setLocalizedMessage(jobDetailEl, 'job.loadingDetails', {}, 'loading')
  allLogEntries = []
  setLocalizedMessage(logEl, 'job.loadingLogs')

  apiFetch(`/api/job/${jobId}`, {
    credentials: 'include'
  })
    .then(async r => {
      if (!r.ok) {
        throw new Error(`HTTP error! status: ${r.status}`)
      }
      return r.json()
    })
    .then(j => {
      currentJobData = j
      renderJobDetails(j)

      // Display file statistics if available
      updateStatisticsDisplay(j.stats)
      updateExpertToggleVisibility(j.stats)
      if (expertToggleEl && expertToggleEl.checked) {
        renderExpertPanel(j.stats)
      } else if (expertPanelEl) {
        expertPanelEl.innerHTML = ''
      }

      if (j.status === 'completed' && currentJobId === j.id && autoStructureJobId !== j.id) {
        autoStructureJobId = j.id
        loadStructureFromJob(j.id)
      }

      // Load stored log entries from job.log
      if (j.log && j.log.length > 0) {
        // Convert logs to consistent format if needed
        allLogEntries = j.log.map(entry => {
          if (typeof entry === 'string') {
            // Old format: just a string
            return { level: 'info', text: entry }
          } else if (typeof entry === 'object' && entry.text) {
            // New format: {level, text}
            return { level: entry.level || 'info', text: entry.text, timestamp: entry.timestamp }
          }
          return { level: 'info', text: String(entry) }
        })
        renderLog()
      } else {
        allLogEntries = []
        if (j.status !== 'running') {
          setLocalizedMessage(logEl, 'job.noLogs')
        }
      }

      // Update top status banner when job is no longer running
      const banner = document.getElementById('status')
      if (banner && currentJobId === j.id && j.status !== 'running') {
        if (j.status === 'completed') {
          setLocalizedMessage(banner, 'job.completed', {}, 'status-message success')
        } else if (j.status === 'failed') {
          setLocalizedMessage(
            banner,
            'job.failed',
            { error: j.error ? `: ${j.error}` : '' },
            'status-message error'
          )
        }
      }

      // If job is still running, start streaming events
      if (j.status === 'running') {
        startEvents(jobId)
      }
    })
    .catch(error => {
      console.error('Error loading job details:', error)
      setLocalizedMessage(
        jobDetailEl,
        'job.errorLoadingDetails',
        { error: error.message },
        'error'
      )
      setLocalizedMessage(logEl, 'job.failedLogs')
    })
}

function showRollbackDialog(jobId) {
  currentJobId = jobId
  apiFetch(`/api/job/${jobId}`)
    .then(r => r.json())
    .then(j => {
      backupSelect.innerHTML = ''
      j.backups.forEach(b => {
        const opt = document.createElement('option')
        opt.value = b.name
        opt.textContent = b.name + ' (' + b.ts + ')'
        backupSelect.appendChild(opt)
      })
      rollbackDialog.showModal()
    })
}

async function deleteJob(jobId) {
  if (!confirm(window.I18N.t('job.deleteConfirm'))) return
  try {
    const res = await apiFetch(`/api/job/${jobId}`, {
      method: 'DELETE',
      credentials: 'include'
    })
    const data = await res.json()
    if (res.ok && data.ok) {
      await Promise.all([refreshJobs(), loadGatewayState()])
      detailSectionEl.style.display = 'none'
      logSectionEl.style.display = 'none'
      statsSectionEl.style.display = 'none'
    } else {
      alert(window.I18N.t('job.deleteFailed', {
        error: data.error || window.I18N.t('common.unknownError')
      }))
    }
  } catch (e) {
    alert(window.I18N.t('job.error', { error: e.message }))
  }
}

async function deployJob(jobId) {
  if (!confirm(window.I18N.t('job.deployConfirm'))) return

  const btn = event.target || document.querySelector(`button[onclick="deployJob('${jobId}')"]`)
  deployingJobIds.add(jobId)
  if (btn) {
    btn.disabled = true
    btn.textContent = window.I18N.t('job.processing')
  }

  try {
    const res = await apiFetch(`/api/job/${jobId}/deploy`, {
      method: 'POST',
      credentials: 'include'
    })
    const data = await res.json()
    if (res.ok && data.success) {
      alert(window.I18N.t('job.deployed', { message: data.message }))
      await loadGatewayState()
    } else {
      alert(window.I18N.t('job.deployError', {
        error: data.error || window.I18N.t('common.unknownError')
      }))
    }
  } catch (e) {
    alert(window.I18N.t('job.error', { error: e.message }))
  } finally {
    deployingJobIds.delete(jobId)
    refreshJobs().catch(error => console.error('Failed to refresh jobs after deploy:', error))
  }
}

async function doRollback() {
  const backup = backupSelect.value
  setLocalizedMessage(rollbackStatusEl, 'rollback.running')
  try {
    const res = await apiFetch(`/api/job/${currentJobId}/rollback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ backup })
    })
    const data = await res.json()
    if (data.ok) {
      setLocalizedMessage(rollbackStatusEl, 'rollback.success', { output: data.output })
      await loadGatewayState()
      setTimeout(() => rollbackDialog.close(), 2000)
    } else {
      setLocalizedMessage(rollbackStatusEl, 'rollback.error', { error: data.error })
    }
  } catch (e) {
    setLocalizedMessage(rollbackStatusEl, 'rollback.error', { error: e.message })
  }
}

async function restartService(service, btn) {
  restartingServices.add(service)
  if (btn) {
    btn.closest('.service-item').querySelectorAll('.service-mutation').forEach(button => {
      button.disabled = true
    })
    btn.textContent = window.I18N.t('service.restarting')
  }
  try {
    const res = await apiFetch('/api/service/restart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ service })
    })
    const data = await res.json()
    if (!data.ok) {
      alert(window.I18N.t('service.restartError', {
        error: window.I18N.translateMessage(data.output || data.error || res.statusText)
      }))
    }
  } catch (e) {
    alert(window.I18N.t('service.restartError', { error: e.message }))
  } finally {
    restartingServices.delete(service)
    refreshServices()
  }
}

function renderServiceActionResult(element, service) {
  const result = serviceActionResults.get(service)
  if (!result) return
  const { key, action, error } = result
  setLocalizedMessage(element, key, {
    action: { i18nKey: `service.control.${action}` },
    error: window.I18N.translateMessage(error || '')
  })
}

async function changeService(service, action, card) {
  const name = service === editorService ? 'KNX Editor' : service
  if (serviceActionsPending.has(service) ||
      !confirm(window.I18N.t(`service.confirm.${action}`, { service: name }))) return
  serviceActionsPending.add(service)
  card.querySelectorAll('.service-mutation').forEach(button => { button.disabled = true })
  serviceActionResults.set(service, { key: 'service.controlPending', action })
  renderServiceActionResult(card.querySelector('.service-action-result'), service)
  try {
    const response = await apiFetch(`/api/service/${service}/actions/${action}`, { method: 'POST' })
    const data = await response.json()
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`)
    if (action === 'install') {
      editorInstallRequestedUntil = Date.now() + 10000
      serviceActionResults.delete(service)
    } else {
      serviceActionResults.set(service, { key: 'service.controlSuccess', action })
      if (service === editorService && ['start', 'stop', 'restart'].includes(action)) {
        editorRuntimeRefreshUntil = Date.now() + 10000
      }
    }
  } catch (error) {
    serviceActionResults.set(service, { key: 'service.controlError', action, error: error.message })
  } finally {
    serviceActionsPending.delete(service)
    await refreshServices()
  }
}

async function loadServiceJournal(service) {
  const requestId = ++journalRequest
  const refresh = document.getElementById('refreshServiceJournal')
  refresh.disabled = true
  serviceJournalContent.textContent = ''
  serviceJournalContent.hidden = true
  setLocalizedMessage(serviceJournalStatus, 'service.journalLoading')
  try {
    const response = await apiFetch(`/api/service/${service}/journal`, { cache: 'no-store' })
    const data = await response.json()
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
    if (requestId !== journalRequest || !serviceJournalDialog.open) return
    clearLocalizedMessage(serviceJournalStatus)
    serviceJournalStatus.textContent = ''
    if (data.text) {
      serviceJournalContent.textContent = data.text
      serviceJournalContent.hidden = false
      serviceJournalContent.scrollTop = serviceJournalContent.scrollHeight
      if (data.truncated) setLocalizedMessage(serviceJournalStatus, 'service.journalTruncated')
    } else {
      setLocalizedMessage(serviceJournalStatus, 'service.journalEmpty')
    }
  } catch (error) {
    if (requestId !== journalRequest || !serviceJournalDialog.open) return
    setLocalizedMessage(serviceJournalStatus, 'service.journalError', {
      error: window.I18N.translateMessage(error.message)
    })
  } finally {
    if (requestId === journalRequest) refresh.disabled = false
  }
}

function openServiceJournal(service) {
  journalService = service
  setLocalizedMessage(document.getElementById('serviceJournalTitle'), 'service.journalTitle', {
    service: service === editorService ? 'KNX Editor' : service
  })
  serviceJournalDialog.showModal()
  loadServiceJournal(service)
}

document.getElementById('refreshServiceJournal').addEventListener('click', () => loadServiceJournal(journalService))

let currentPreviewData = null  // Store current preview data for view switching
let currentJobDiff = null

function renderJobDiff(jobId, diffs, openDialog = false) {
  const dialog = document.getElementById('filePreviewDialog')
  const content = document.getElementById('previewContent')
  const diffContent = document.getElementById('diffContent')
  const title = document.getElementById('previewFileName')
  const finalBtn = document.getElementById('viewModeFinal')
  const diffBtn = document.getElementById('viewModeDiff')
  const legend = document.getElementById('diffLegend')

  finalBtn.classList.remove('active')
  diffBtn.classList.add('active')
  legend.style.display = 'flex'
  content.style.display = 'none'
  diffContent.style.display = 'block'
  title.textContent = window.I18N.t('job.diffTitle', { id: jobId })

  const fileNames = Object.keys(diffs)
  if (!fileNames.length) {
    diffContent.innerHTML = `<div class="muted">${window.I18N.t('filePreview.noDiffs')}</div>`
  } else {
    let html = ''
    if (diffs['unknown_report.json']) {
      html += '<h4>unknown_report.json</h4>'
      html += renderBackendDiff(diffs['unknown_report.json'])
    }
    for (const filename of fileNames) {
      if (filename === 'unknown_report.json') continue
      html += `<h4>${filename}</h4>`
      html += renderBackendDiff(diffs[filename])
    }
    diffContent.innerHTML = html
  }

  if (openDialog) dialog.showModal()
}

async function showDiff(jobId) {
  currentJobId = jobId
  try {
    const res = await apiFetch(`/api/job/${jobId}/diff`, { credentials: 'include' })
    if (!res.ok) throw new Error(`Diff API error ${res.status}`)
    const diffs = await res.json()
    currentJobDiff = { jobId, diffs }
    renderJobDiff(jobId, diffs, true)
  } catch (e) {
    alert(window.I18N.t('filePreview.diffLoadFailed', { error: e.message }))
  }
}

function resolvePreviewPath(filename) {
  const normalizedPath = filename.replace(/\\/g, '/')

  if (currentStatsData && currentStatsData[filename] && currentStatsData[filename].real_path) {
    return currentStatsData[filename].real_path
  }

  if (!normalizedPath.startsWith('openhab/') && !normalizedPath.startsWith('/') && !normalizedPath.includes(':')) {
    return 'openhab/' + normalizedPath
  }

  return normalizedPath
}

async function previewFile(filename) {
  try {
    currentJobDiff = null
    // Normalize path separators (backslash to forward slash) for cross-platform compatibility
    const normalizedPath = filename.replace(/\\/g, '/')

    // Show loading state and reset UI
    const dialog = document.getElementById('filePreviewDialog')
    const content = document.getElementById('previewContent')
    const diffContent = document.getElementById('diffContent')
    const title = document.getElementById('previewFileName')
    const finalBtn = document.getElementById('viewModeFinal')
    const diffBtn = document.getElementById('viewModeDiff')
    const legend = document.getElementById('diffLegend')

    // Reset to final view state
    title.textContent = filename
    setLocalizedMessage(content, 'filePreview.loading')
    content.style.display = 'block'
    diffContent.innerHTML = ''
    diffContent.style.display = 'none'
    legend.style.display = 'none'
    finalBtn.classList.add('active')
    diffBtn.classList.remove('active')

    dialog.showModal()

    // Resolve the actual path to fetch
    let path = resolvePreviewPath(filename)

    // Fetch current file content
    let url = `/api/file/preview?path=${encodeURIComponent(path)}`
    if (currentJobId) url += `&job_id=${currentJobId}`
    const res = await apiFetch(url)
    if (!res.ok) {
      const error = await res.json()
      throw new Error(error.error || 'Failed to load file')
    }
    const data = await res.json()

    // Try to fetch original file from Live configuration
    let originalData = null
    try {
      const liveRes = await apiFetch(`/api/file/preview?path=openhab/${normalizedPath}`)
      if (liveRes.ok) {
        originalData = await liveRes.json()
      }
    } catch (e) {
      // Live file might not exist (new file)
      console.log('Live file not found:', e)
    }



    // Fetch diff from backend
    let diffData = null
    if (currentJobId) {
      try {
        const diffRes = await apiFetch(`/api/job/${currentJobId}/file/diff?path=openhab/${normalizedPath}`)
        if (diffRes.ok) {
          diffData = await diffRes.json()
        }
      } catch (e) {
        console.log('Diff fetch failed:', e)
      }
    }

    // Store data for view switching
    currentPreviewData = {
      filename: filename,
      current: data,
      original: originalData,
      diff: diffData
    }

    // Display final view by default
    switchViewMode('final')

    // Add file size info
    if (data.size) {
      const sizeKB = (data.size / 1024).toFixed(2)
      title.textContent = `${filename} (${sizeKB} KB)`
    }
  } catch (e) {
    alert(window.I18N.t('filePreview.errorLoading', {
      error: e.message || '',
      hint: getFilePreviewHint(e.message || '')
    }))
    document.getElementById('filePreviewDialog').close()
  }
}

async function downloadReport(filename) {
  try {
    const path = resolvePreviewPath(filename)
    let url = `/api/file/preview?path=${encodeURIComponent(path)}`
    if (currentJobId) url += `&job_id=${currentJobId}`

    const res = await apiFetch(url)
    if (!res.ok) {
      const error = await res.json().catch(() => ({}))
      throw new Error(error.error || `HTTP ${res.status}`)
    }
    const data = await res.json()
    const blob = new Blob([data.content || ''], { type: 'application/json' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = filename.split('/').pop()
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(link.href)
  } catch (e) {
    const msg = e.message || ''
    const hint = msg.includes('access denied')
      ? '\n\nHinweis: Diese Datei ist nicht im erlaubten Pfad.'
      : msg.includes('file not found')
        ? '\n\nHinweis: Datei existiert (noch) nicht.'
        : ''
    alert(window.I18N.t('filePreview.reportDownloadFailed', {
      error: msg,
      hint: getFilePreviewHint(msg)
    }))
  }
}

async function copyReport(filename) {
  try {
    const path = resolvePreviewPath(filename)
    let url = `/api/file/preview?path=${encodeURIComponent(path)}`
    if (currentJobId) url += `&job_id=${currentJobId}`

    const res = await apiFetch(url)
    if (!res.ok) {
      const error = await res.json().catch(() => ({}))
      throw new Error(error.error || `HTTP ${res.status}`)
    }
    const data = await res.json()
    await navigator.clipboard.writeText(data.content || '')
    alert(window.I18N.t('filePreview.reportCopied'))
  } catch (e) {
    const msg = e.message || ''
    const hint = msg.includes('access denied')
      ? '\n\nHinweis: Diese Datei ist nicht im erlaubten Pfad.'
      : msg.includes('file not found')
        ? '\n\nHinweis: Datei existiert (noch) nicht.'
        : ''
    alert(window.I18N.t('filePreview.copyFailed', {
      error: msg,
      hint: getFilePreviewHint(msg)
    }))
  }
}

function getFilePreviewHint(message) {
  if (message.includes('access denied')) return window.I18N.t('filePreview.accessDenied')
  if (message.includes('file not found')) return window.I18N.t('filePreview.notFound')
  return ''
}

function switchViewMode(mode) {
  if (!currentPreviewData) return

  const content = document.getElementById('previewContent')
  const diffContent = document.getElementById('diffContent')
  const finalBtn = document.getElementById('viewModeFinal')
  const diffBtn = document.getElementById('viewModeDiff')
  const legend = document.getElementById('diffLegend')

  if (mode === 'final') {
    // Show final view
    content.style.display = 'block'
    diffContent.style.display = 'none'
    legend.style.display = 'none'
    finalBtn.classList.add('active')
    diffBtn.classList.remove('active')

    clearLocalizedMessage(content)
    content.textContent = currentPreviewData.current.content
  } else if (mode === 'diff') {
    // Show diff view
    content.style.display = 'none'
    diffContent.style.display = 'block'
    legend.style.display = 'flex'
    finalBtn.classList.remove('active')
    diffBtn.classList.add('active')

    // Generate diff
    let html = ''
    if (currentPreviewData.diff) {
      html = renderBackendDiff(currentPreviewData.diff)
    } else {
      const original = currentPreviewData.original ? currentPreviewData.original.content : ''
      const current = currentPreviewData.current.content
      html = generateDiff(original, current)
    }
    diffContent.innerHTML = html
  }
}

function renderBackendDiff(diffEntries) {
  let html = ''
  for (const entry of diffEntries) {
    const lineClass = entry.type === 'added' ? 'added' :
      entry.type === 'removed' ? 'removed' : 'unchanged'

    const linePrefix = entry.type === 'added' ? '+' :
      entry.type === 'removed' ? '-' : ' '

    const escapedLine = escapeHtml(entry.line)
    const displayLineNum = (entry.type === 'removed') ? '-' : entry.curr_ln

    html += `<div class="diff-line ${lineClass}">` +
      `<span class="diff-line-number">${linePrefix} ${displayLineNum}</span>` +
      `<span class="diff-line-content">${escapedLine}</span>` +
      `</div>`
  }
  return html || `<div class="diff-line unchanged"><span class="diff-line-number"> </span><span class="diff-line-content">${window.I18N.t('filePreview.emptyDiff')}</span></div>`
}

function generateDiff(originalText, currentText) {
  const originalLines = originalText.split('\n')
  const currentLines = currentText.split('\n')

  // Simple line-by-line diff algorithm
  const diff = computeLineDiff(originalLines, currentLines)

  // Generate HTML
  let html = ''
  let lineNum = 1

  for (const entry of diff) {
    const lineClass = entry.type === 'added' ? 'added' :
      entry.type === 'removed' ? 'removed' :
        entry.type === 'modified' ? 'modified' : 'unchanged'

    const linePrefix = entry.type === 'added' ? '+' :
      entry.type === 'removed' ? '-' :
        entry.type === 'modified' ? '~' : ' '

    const escapedLine = escapeHtml(entry.line)

    // Only show line numbers for unchanged and added lines (final file)
    const displayLineNum = (entry.type === 'removed') ? '-' : lineNum

    html += `<div class="diff-line ${lineClass}">` +
      `<span class="diff-line-number">${linePrefix} ${displayLineNum}</span>` +
      `<span class="diff-line-content">${escapedLine}</span>` +
      `</div>`

    // Increment line number for non-removed lines
    if (entry.type !== 'removed') {
      lineNum++
    }
  }

  return html || `<div class="diff-line unchanged"><span class="diff-line-number"> </span><span class="diff-line-content">${window.I18N.t('filePreview.emptyFile')}</span></div>`
}

function computeLineDiff(original, current) {
  // Simple diff algorithm: find matching and non-matching lines
  const result = []
  const maxLen = Math.max(original.length, current.length)

  let i = 0, j = 0

  while (i < original.length || j < current.length) {
    const origLine = i < original.length ? original[i] : null
    const currLine = j < current.length ? current[j] : null

    if (origLine === null) {
      // Only current line exists (added)
      result.push({ type: 'added', line: currLine })
      j++
    } else if (currLine === null) {
      // Only original line exists (removed)
      result.push({ type: 'removed', line: origLine })
      i++
    } else if (origLine === currLine) {
      // Lines match (unchanged)
      result.push({ type: 'unchanged', line: currLine })
      i++
      j++
    } else {
      // Lines differ - check if it's a modification or add/remove
      // Look ahead to see if current line appears later in original (insertion)
      const currInOrigLater = original.slice(i + 1, i + 5).indexOf(currLine)
      // Look ahead to see if original line appears later in current (deletion)
      const origInCurrLater = current.slice(j + 1, j + 5).indexOf(origLine)

      if (currInOrigLater >= 0 && (origInCurrLater < 0 || currInOrigLater < origInCurrLater)) {
        // Current line appears soon in original - treat as deletion of original lines
        result.push({ type: 'removed', line: origLine })
        i++
      } else if (origInCurrLater >= 0) {
        // Original line appears soon in current - treat as addition
        result.push({ type: 'added', line: currLine })
        j++
      } else {
        // Lines are modified (simple replacement)
        result.push({ type: 'removed', line: origLine })
        result.push({ type: 'added', line: currLine })
        i++
        j++
      }
    }
  }

  return result
}

let packagePollTimeout = null
let packagePollInFlight = false
let packagePollRequested = false
let packagePollCompletionStage = 0
let servicesRefreshGeneration = 0
let cloudInfoGeneration = 0
let cloudSecretVisible = false
let cloudInfoDataCache = null
let cloudInfoDataCacheGeneration = 0
const serviceDataCache = new Map()
const serviceDataCacheGeneration = new Map()

function renderPackageOperationError(statusEl) {
  if (!currentPackageOperationError) return false
  if (currentPackageOperationErrorHasPrefix) {
    setLocalizedMessage(statusEl, 'service.operationFailed', {
      error: window.I18N.translateMessage(currentPackageOperationError)
    })
  } else {
    setTranslatedMessage(statusEl, currentPackageOperationError)
  }
  return true
}

function updateCurrentPackageTask(task) {
  const previousTask = currentPackageTask
  if (currentPackageOperationError && previousTask &&
      (previousTask.state !== task.state || previousTask.action !== task.action)) {
    currentPackageOperationError = null
    currentPackageOperationErrorHasPrefix = false
  }
  currentPackageTask = task
}

function renderPackageOperationStatus(task) {
  const statusEl = document.getElementById('packageOperationStatus')
  if (!statusEl) return
  if (renderPackageOperationError(statusEl)) return
  if (!task || task.state === 'idle') {
    clearLocalizedMessage(statusEl)
    statusEl.textContent = ''
    return
  }
  setLocalizedMessage(statusEl, 'service.packageStatus', {
    action: localizedPackageAction(task.action),
    message: window.I18N.translateMessage(task.message || '')
  })
}

function localizedServiceStatus(status) {
  const normalizedStatus = String(status || '').toLowerCase()
  const statusKeys = {
    active: 'service.active',
    inactive: 'service.inactive',
    failed: 'service.statusFailed',
    activating: 'service.statusActivating',
    deactivating: 'service.statusDeactivating',
    reloading: 'service.statusReloading',
    maintenance: 'service.statusMaintenance',
    refreshing: 'service.statusRefreshing',
    unknown: 'service.statusUnknown',
    error: 'service.statusError',
    'not-found': 'service.statusNotFound',
    unsupported: 'service.statusUnsupported'
  }
  const translationKey = statusKeys[normalizedStatus]
  return translationKey
    ? window.I18N.t(translationKey)
    : (status || window.I18N.t('service.statusUnknown'))
}

function localizedPackageAction(action) {
  const value = String(action || '')
  const key = `service.action.${value.toLowerCase()}`
  return window.I18N.catalogs[window.I18N.getLanguage()][key]
    ? window.I18N.t(key)
    : value
}

function startPackageOperationPolling() {
  packagePollCompletionStage = 0
  packagePollRequested = true
  if (packagePollTimeout || packagePollInFlight) return

  const poll = async () => {
    packagePollTimeout = null
    packagePollInFlight = true
    packagePollRequested = false
    let continuePolling = true
    const statusEl = document.getElementById('packageOperationStatus')
    try {
      const response = await apiFetch('/api/service/updates/status')
      if (!response.ok) throw new Error('Status unavailable')
      const task = await response.json()
      updateCurrentPackageTask(task)
      renderPackageOperationStatus(task)
      if (task.state === 'running') {
        if (packagePollCompletionStage > 0) {
          packagePollCompletionStage = 0
          await refreshServices()
        }
      } else if (packagePollCompletionStage < 2) {
        await refreshServices()
        packagePollCompletionStage = packagePollRequested
          ? 1
          : packagePollCompletionStage + 1
      } else {
        packagePollCompletionStage = 0
        continuePolling = false
        document.getElementById('refreshPackagesBtn').disabled = false
      }
    } catch (e) {
      if (!renderPackageOperationError(statusEl)) {
        setLocalizedMessage(statusEl, 'service.statusUnavailable', { error: e.message })
      }
    } finally {
      packagePollInFlight = false
      if (continuePolling || packagePollRequested) packagePollTimeout = setTimeout(poll, 2000)
    }
  }

  packagePollTimeout = setTimeout(poll, 2000)
}

async function loadEditorService() {
  try {
    const response = await apiFetch(`/api/service/${editorService}/status`, {
      cache: 'no-store', signal: AbortSignal.timeout(6000)
    })
    if (!response.ok) return null
    const status = await response.json()
    if (!status.editor || status.status === 'unsupported') return null
    if (status.active && status.panel_enabled) {
      try {
        const proxy = await apiFetch('/knx-editor/status', {
          cache: 'no-store', signal: AbortSignal.timeout(3000)
        })
        status.proxy_state = (await proxy.json()).state
      } catch {
        status.proxy_state = null
      }
    }
    return status
  } catch {
    return null
  }
}

function renderEditorService(status) {
  clearTimeout(editorPollTimeout)
  if (!status) return null
  if (status.installed || status.status === 'installing') editorInstallRequestedUntil = 0
  const installing = status.status === 'installing' || Date.now() < editorInstallRequestedUntil
  if (installing || Date.now() < editorRuntimeRefreshUntil) {
    editorPollTimeout = setTimeout(refreshServices, 2000)
  }

  const t = window.I18N.t
  const card = document.createElement('div')
  card.className = 'service-item'
  card.dataset.serviceName = editorService
  const autostartKey = {
    enabled: 'service.autostartEnabled',
    'enabled-runtime': 'service.autostartRuntime',
    disabled: 'service.autostartDisabled',
    mixed: 'service.editorMixedAutostart'
  }[status.unit_file_state] || 'service.statusUnknown'
  const statusText = installing ? t('service.editorInstalling')
    : status.install_failed ? t('service.editorInstallFailed')
      : status.status === 'degraded' ? t('service.editorDegraded')
        : status.status === 'not-found' ? t('service.editorNotInstalled')
          : localizedServiceStatus(status.status)
  const busy = installing || serviceActionsPending.has(editorService)
  const canManage = status.manage_available && status.can_manage && !busy
  const proxyMessages = {
    ready: '',
    proxy_missing: 'editor.proxyMissing',
    editor_unavailable: 'editor.stopped'
  }
  const setupMessage = status.installed && !status.panel_enabled ? 'service.editorEnablePanel'
    : status.active ? (proxyMessages[status.proxy_state] ?? 'editor.proxyUnavailable')
      : status.installed ? 'service.editorSetOrigin' : ''
  const actionButton = (action, disabled, label = `service.control.${action}`) =>
    `<button type="button" class="service-restart-btn service-mutation" data-service-action="${action}"
      ${disabled ? 'disabled' : ''}>${t(label)}</button>`
  const startControls = status.installed ? [
    actionButton('start', !canManage || status.active),
    actionButton('stop', !canManage || !status.can_stop),
    actionButton('restart', !canManage, 'service.restart')
  ] : [actionButton('install', !canManage || !status.install_available)]
  if (status.installed && status.unit_file_state !== 'enabled') startControls.push(actionButton('enable', !canManage))
  if (status.installed && status.unit_file_state !== 'disabled') startControls.push(actionButton('disable', !canManage))
  card.innerHTML = `
    <div class="service-header">
      <span class="service-name">KNX Editor</span>
      <div class="service-status-wrapper">
        <span class="service-status ${status.active ? 'active' : 'inactive'}">${escapeHtml(statusText)}</span>
        ${status.installed ? `<span class="service-autostart">${t('service.autostart', { state: t(autostartKey) })}</span>` : ''}
      </div>
    </div>
    ${!status.can_manage ? `<p class="muted">${t('service.message.managePassword')}</p>`
      : !status.manage_available ? `<p class="muted">${t('service.message.permissionsMissing')}</p>` : ''}
    ${!status.installed && status.install_available && !status.dietpi
      ? `<p class="muted">${t('service.editorDebianPrerequisites')}</p>` : ''}
    ${setupMessage ? `<p class="muted">${t(setupMessage)}</p>` : ''}
    <div class="service-actions">
      ${startControls.join('')}
      <button type="button" class="service-restart-btn service-journal-btn"
        ${status.journal_available && status.can_manage ? '' : 'disabled'}>${t('service.journal')}</button>
      ${status.panel_enabled && status.installed
        ? `<a class="btn-secondary" href="/knx-editor-panel">${t('service.editorOpen')}</a>` : ''}
    </div>
    <div class="service-action-result" role="status"></div>
  `
  card.querySelectorAll('[data-service-action]').forEach(button => {
    button.addEventListener('click', () => changeService(editorService, button.dataset.serviceAction, card))
  })
  card.querySelector('.service-journal-btn').addEventListener('click', () => openServiceJournal(editorService))
  renderServiceActionResult(card.querySelector('.service-action-result'), editorService)
  return card
}

async function refreshServices() {
  const refreshGeneration = ++servicesRefreshGeneration
  const services = ['openhab.service', 'evcc.service']
  const serviceItems = document.createDocumentFragment()
  const editorStatus = loadEditorService()
  let task = currentPackageTask || { state: 'idle' }
  let packageStatusReceived = false
  try {
    const taskResponse = await apiFetch('/api/service/updates/status')
    if (taskResponse.ok) {
      task = await taskResponse.json()
      packageStatusReceived = true
    }
  } catch (e) { console.error('Package status unavailable:', e) }
  if (refreshGeneration !== servicesRefreshGeneration) return
  if (packageStatusReceived) updateCurrentPackageTask(task)
  const busy = task.state === 'running'
  if (busy) startPackageOperationPolling()
  document.getElementById('refreshPackagesBtn').disabled = busy
  renderPackageOperationStatus(task)

  const serviceDataEntries = await Promise.all(services.map(async service => {
    try {
      const pkg = service.split('.')[0]
      const [res, versionRes] = await Promise.all([
        apiFetch(`/api/service/${service}/status`),
        apiFetch(`/api/service/${pkg}/version`)
      ])
      if (!res.ok || !versionRes.ok) {
        throw new Error(`Service data unavailable (HTTP ${!res.ok ? res.status : versionRes.status})`)
      }
      const serviceData = {
        status: await res.json(),
        version: await versionRes.json()
      }
      const cachedGeneration = serviceDataCacheGeneration.get(service) ?? 0
      if (refreshGeneration >= cachedGeneration) {
        serviceDataCache.set(service, serviceData)
        serviceDataCacheGeneration.set(service, refreshGeneration)
      }
      return [service, serviceData]
    } catch (e) {
      console.error('Error fetching service status:', e)
      return [service, serviceDataCache.get(service)]
    }
  }))
  if (refreshGeneration !== servicesRefreshGeneration) return
  const serviceDataByName = new Map(serviceDataEntries)

  for (const service of services) {
    const serviceData = serviceDataByName.get(service)
    if (refreshGeneration !== servicesRefreshGeneration) return
    if (!serviceData) continue

    const { status, version } = serviceData
    const pkg = service.split('.')[0]
    const div = document.createElement('div')
    div.className = 'service-item'
    div.dataset.serviceName = service
    const restarting = restartingServices.has(service)
    const changing = serviceActionsPending.has(service)
    const updating = busy && task.action === pkg
    const serviceAvailable = !['not-found', 'unknown', 'error', 'unsupported'].includes(status.status)
    const canStart = ['inactive', 'failed'].includes(status.status)
    const canStop = status.active
    const autostartState = status.unit_file_state
    const autostartAction = {
      enabled: 'disable', 'enabled-runtime': 'enable', disabled: 'enable'
    }[autostartState]
    const autostartKey = {
      enabled: 'service.autostartEnabled',
      'enabled-runtime': 'service.autostartRuntime',
      disabled: 'service.autostartDisabled'
    }[autostartState]
    const autostartText = autostartKey ? window.I18N.t(autostartKey) :
      (autostartState || window.I18N.t('service.statusUnknown'))
    const controlsBusy = restarting || changing || updating

    const statusClass = status.active ? 'active' : 'inactive'
    const statusText = status.status
      ? localizedServiceStatus(status.status)
      : window.I18N.t(status.active ? 'service.active' : 'service.inactive')

    let extraInfo = ''
    if (status.active && status.uptime_str) {
      extraInfo = `<div class="service-uptime">${window.I18N.t('service.since')} ${escapeHtml(status.uptime_str)}</div>`
    } else if (!status.active && status.last_run_str) {
      extraInfo = `<div class="service-uptime">${window.I18N.t('service.lastActive')} ${escapeHtml(status.last_run_str)}</div>`
    }

    div.innerHTML = `
      <div class="service-header">
        <span class="service-name">${escapeHtml(service)}</span>
        <div class="service-status-wrapper">
           <span class="service-status ${statusClass}">${escapeHtml(statusText)}</span>
           ${extraInfo}
           <span class="service-autostart">${escapeHtml(window.I18N.t('service.autostart', { state: autostartText }))}</span>
        </div>
      </div>
      <div class="service-version">${window.I18N.t('service.installed')} ${escapeHtml(version.installed || '—')}<br>
        ${window.I18N.t('service.aptCandidate')} ${escapeHtml(version.candidate || '—')}<br>
        ${escapeHtml(window.I18N.translateMessage(version.message || ''))}</div>
      <div class="service-actions">
        <button type="button" class="service-restart-btn service-mutation" data-service-action="start"
          ${!canStart || autostartState?.startsWith('masked') || controlsBusy ? 'disabled' : ''}>${window.I18N.t('service.control.start')}</button>
        <button type="button" class="service-restart-btn service-mutation" data-service-action="stop"
          ${!canStop || controlsBusy ? 'disabled' : ''}>${window.I18N.t('service.control.stop')}</button>
        <button type="button" class="service-restart-btn restart-btn service-mutation"
          ${!serviceAvailable || controlsBusy ? 'disabled' : ''}>${window.I18N.t(restarting ? 'service.restarting' : 'service.restart')}</button>
        ${autostartAction ? `<button type="button" class="service-restart-btn service-mutation"
          data-service-action="${autostartAction}" ${!serviceAvailable || controlsBusy ? 'disabled' : ''}>
          ${window.I18N.t(`service.control.${autostartAction}`)}</button>` : ''}
        <button type="button" class="service-restart-btn service-journal-btn"
          ${!serviceAvailable ? 'disabled' : ''}>${window.I18N.t('service.journal')}</button>
        <button type="button" class="service-restart-btn upgrade-btn service-mutation"
          ${!version.supported || !version.update_available || busy || controlsBusy ? 'disabled' : ''}>
          ${window.I18N.t(version.update_available ? 'service.update' : 'service.noUpdate')}</button>
      </div>
      <div class="service-action-result" role="status"></div>
    `
    div.querySelector('.restart-btn').addEventListener('click', e => restartService(service, e.currentTarget))
    div.querySelectorAll('[data-service-action]').forEach(button => {
      button.addEventListener('click', () => changeService(service, button.dataset.serviceAction, div))
    })
    div.querySelector('.service-journal-btn').addEventListener('click', () => openServiceJournal(service))
    renderServiceActionResult(div.querySelector('.service-action-result'), service)
    div.querySelector('.upgrade-btn').addEventListener('click', () => {
      if (confirm(window.I18N.t('service.confirmUpdate', {
        service,
        installed: version.installed,
        candidate: version.candidate
      }))) {
        startPackageOperation(pkg, version.candidate)
      }
    })
    serviceItems.appendChild(div)
  }
  const optionalEditor = await editorStatus
  if (refreshGeneration !== servicesRefreshGeneration) return
  const editorCard = renderEditorService(optionalEditor)
  if (editorCard) serviceItems.appendChild(editorCard)
  const existingCloudCard = document.getElementById('cloud-info-card')
  servicesListEl.replaceChildren(serviceItems)
  if (existingCloudCard) servicesListEl.appendChild(existingCloudCard)
  await loadCloudInfo()
}

async function startPackageOperation(action, version = null) {
  const statusEl = document.getElementById('packageOperationStatus')
  currentPackageOperationError = null
  currentPackageOperationErrorHasPrefix = false
  renderPackageOperationStatus(currentPackageTask)
  try {
    const response = await apiFetch(`/api/service/updates/${action}`, {
      method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest', 'Content-Type': 'application/json' },
      body: JSON.stringify({ version })
    })
    const result = await response.json()
    if (!response.ok) {
      currentPackageOperationError = result.error || result.message || ''
      currentPackageOperationErrorHasPrefix = false
      renderPackageOperationError(statusEl)
      return
    }
    currentPackageOperationError = null
    currentPackageOperationErrorHasPrefix = false
    const startedTask = {
      action,
      state: 'running',
      message: window.I18N.t('service.message.startingApt')
    }
    updateCurrentPackageTask(startedTask)
    renderPackageOperationStatus(startedTask)
    document.getElementById('refreshPackagesBtn').disabled = true
    document.querySelectorAll('#servicesList .upgrade-btn').forEach(button => {
      button.disabled = true
    })
    if (action !== 'refresh') {
      document.querySelectorAll(`[data-service-name="${action}.service"] .service-mutation`).forEach(button => {
        button.disabled = true
      })
    }
    startPackageOperationPolling()
  } catch (e) {
    currentPackageOperationError = e.message
    currentPackageOperationErrorHasPrefix = true
    renderPackageOperationError(statusEl)
  }
}

async function loadCloudInfo() {
  const refreshGeneration = ++cloudInfoGeneration

  try {
    const res = await apiFetch('/api/openhab/cloud-info')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (refreshGeneration >= cloudInfoDataCacheGeneration) {
      cloudInfoDataCache = data
      cloudInfoDataCacheGeneration = refreshGeneration
    }
    if (refreshGeneration === cloudInfoDataCacheGeneration) {
      renderCloudInfoCard(cloudInfoDataCache)
    }
  } catch (e) {
    console.error('Failed to load cloud info:', e)
    if (refreshGeneration === cloudInfoGeneration && cloudInfoDataCache) {
      renderCloudInfoCard(cloudInfoDataCache)
    }
  }
}

function renderCloudInfoCard(data) {
  const card = document.createElement('div')
  card.id = 'cloud-info-card'
  card.className = 'cloud-info-card'
  const previousCard = document.getElementById('cloud-info-card')
  const wasSecretVisible = cloudSecretVisible || !!(
    previousCard && previousCard.querySelector('#cloud-secret-val') &&
    !previousCard.querySelector('#cloud-secret-val').classList.contains('cloud-secret-masked')
  )

  const uuidVal = data.uuid || null
  const secretVal = data.secret || null

  if (!uuidVal && !secretVal) {
    card.innerHTML = `
      <div class="cloud-info-header">
        <span class="cloud-info-title">☁️ ${window.I18N.t('service.cloudTitle')}</span>
      </div>
      <div class="cloud-info-not-found">
        ${window.I18N.t('service.cloudNotFound')}<br>
        <small>${window.I18N.t('service.cloudExpected')} <code>/var/lib/openhab/uuid</code> ${window.I18N.t('service.and')} <code>/var/lib/openhab/openhabcloud/secret</code></small>
      </div>`
  } else {
    const masked = secretVal
      ? secretVal.substring(0, 8) + '•'.repeat(Math.max(0, secretVal.length - 8))
      : '—'
    card.innerHTML = `
      <div class="cloud-info-header">
        <span class="cloud-info-title">☁️ ${window.I18N.t('service.cloudTitle')}</span>
        <small class="cloud-info-hint">${window.I18N.t('service.cloudSetupHint')}</small>
      </div>
      <div class="cloud-info-row">
        <span class="cloud-info-label">UUID</span>
        <span class="cloud-info-value" id="cloud-uuid-val">${uuidVal || '—'}</span>
        <button class="cloud-copy-btn" onclick="copyCloudValue('cloud-uuid-val', this, false)" title="${window.I18N.t('service.copyUuid')}">📋</button>
      </div>
      <div class="cloud-info-row">
        <span class="cloud-info-label">Secret</span>
        <span class="cloud-info-value ${wasSecretVisible ? '' : 'cloud-secret-masked'}" id="cloud-secret-val"
          data-full="${secretVal || ''}" data-masked="${masked}">${wasSecretVisible ? (secretVal || '—') : masked}</span>
        <button class="cloud-toggle-btn" onclick="toggleSecret()" title="${window.I18N.t('service.showSecret')}">👁</button>
        <button class="cloud-copy-btn" onclick="copyCloudValue('cloud-secret-val', this, true)" title="${window.I18N.t('service.copySecret')}">📋</button>
      </div>
      ${data.uuid_path ? `<div class="cloud-info-paths"><small>📁 ${data.uuid_path}</small></div>` : ''}
    `
  }
  if (previousCard) previousCard.replaceWith(card)
  else servicesListEl.appendChild(card)
}

function toggleSecret() {
  const el = document.getElementById('cloud-secret-val')
  if (!el) return
  if (el.classList.contains('cloud-secret-masked')) {
    el.textContent = el.dataset.full || '—'
    el.classList.remove('cloud-secret-masked')
    cloudSecretVisible = true
  } else {
    el.textContent = el.dataset.masked || '—'
    el.classList.add('cloud-secret-masked')
    cloudSecretVisible = false
  }
}

function copyCloudValue(elId, btn, useDataFull) {
  const el = document.getElementById(elId)
  if (!el) return
  const val = useDataFull ? (el.dataset.full || el.textContent) : el.textContent
  navigator.clipboard.writeText(val).then(() => {
    const orig = btn.textContent
    btn.textContent = '✅'
    setTimeout(() => { btn.textContent = orig }, 1500)
  })
}

// Log level filtering
if (logLevelFilterEl) {
  logLevelFilterEl.addEventListener('change', (e) => {
    logLevelFilter = e.target.value
    renderLog()
  })
}

async function loadStructureFromJob(jobId) {
  const statusEl = document.getElementById('status')
  const previewSection = document.getElementById('preview-section')

  // Show loading status
  setLocalizedMessage(statusEl, 'structure.loading', {}, 'status-message')

  try {
    // First check if the job is completed before attempting to load structure
    const jobRes = await apiFetch(`/api/job/${jobId}`)
    if (!jobRes.ok) {
      setLocalizedMessage(
        statusEl,
        'structure.statusFailed',
        { status: jobRes.status },
        'status-message error'
      )
      return
    }
    const job = await jobRes.json();

    if (job.status !== 'completed') {
      // Wait for job to complete with timeout
      const timeout = 30000; // 30 seconds
      const startTime = Date.now();

      while (job.status !== 'completed' && Date.now() - startTime < timeout) {
        await new Promise(resolve => setTimeout(resolve, 1000)); // Wait 1 second

        const updatedJobRes = await apiFetch(`/api/job/${jobId}`)
        if (updatedJobRes.ok) {
          const updatedJob = await updatedJobRes.json();
          job.status = updatedJob.status;

          if (updatedJob.status === 'completed') {
            setLocalizedMessage(statusEl, 'structure.jobCompleted', {}, 'status-message')
            break;
          } else if (updatedJob.status === 'failed') {
            if (updatedJob.error) {
              setLocalizedMessage(
                statusEl,
                'structure.jobFailed',
                { error: updatedJob.error },
                'status-message error'
              )
            } else {
              setLocalizedMessage(statusEl, 'structure.jobFailedUnknown', {}, 'status-message error')
            }
            return
          }
        }
      }

      if (job.status !== 'completed') {
        setLocalizedMessage(
          statusEl,
          'structure.timeout',
          { seconds: timeout / 1000 },
          'status-message error'
        )
        return
      }
    }

    setLocalizedMessage(statusEl, 'structure.retrieving', {}, 'status-message')

    const res = await apiFetch(`/api/job/${jobId}/preview`)
    if (!res.ok) {
      const error = await res.json()
      if (error.error) {
        throw new Error(error.error)
      }
      setLocalizedMessage(statusEl, 'structure.previewFailed', {}, 'status-message error')
      return
    }
    const preview = await res.json()

    currentPreviewMetadata = preview.metadata
    displayBuildingPreview(preview)

    // Show preview section
    previewSection.style.display = 'block'

    setLocalizedMessage(statusEl, 'structure.loaded', {}, 'status-message success')

    // Scroll to preview
    previewSection.scrollIntoView({ behavior: 'smooth' })
  } catch (e) {
    setLocalizedMessage(statusEl, 'structure.error', { error: e.message }, 'status-message error')
    console.error('Error loading structure from job:', e);
  }
}

function renderLog() {
  let filtered = allLogEntries
  if (logLevelFilter !== 'all') {
    filtered = allLogEntries.filter(entry => entry.level === logLevelFilter)
  }

  // Render with color coding based on log level
  const html = filtered.map(entry => {
    const levelClass = `log-level-${entry.level}`
    const timestamp = entry.timestamp != null ? `[${localizedTime(entry.timestamp)}] ` : ''
    return `<div class="log-entry ${levelClass}">${escapeHtml(timestamp + window.I18N.translateMessage(entry.text))}</div>`
  }).join('')

  clearLocalizedMessage(logEl)
  logEl.innerHTML = html
  logEl.scrollTop = logEl.scrollHeight
}

document.addEventListener('knx-language-change', () => {
  refreshLocalizedMessages()
  if (currentVersionData) renderVersionBadge(currentVersionData)
  if (allLogEntries.length > 0) renderLog()
  if (currentJobData) renderJobDetails(currentJobData)
  if (currentStatsData) updateStatisticsDisplay(currentStatsData)
  if (expertToggleEl && expertToggleEl.checked && currentStatsData) {
    renderExpertPanel(currentStatsData)
  }
  if (currentReportData || currentReportError) renderReportContent()
  if (currentBuildingPreview) displayBuildingPreview(currentBuildingPreview)
  renderPackageOperationStatus(currentPackageTask)
  renderGatewayState()
  renderGatewayActionError()
  updateGatewayFormatControls()
  updateGatewayLiveActionControls()
  const filePreviewDialog = document.getElementById('filePreviewDialog')
  if (filePreviewDialog?.open && document.getElementById('diffContent').style.display !== 'none') {
    if (currentJobDiff) {
      renderJobDiff(currentJobDiff.jobId, currentJobDiff.diffs)
    } else if (currentPreviewData) {
      switchViewMode('diff')
    }
  }
  const updateDialog = document.getElementById('updateDialog')
  if (updateDialog?.open && latestVersionData) renderUpdateDialog(latestVersionData)
  refreshServices()
  refreshJobs()
})

function escapeHtml(text) {
  const map = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#039;'
  }
  return text.replace(/[&<>"']/g, m => map[m])
}

window.escapeHtml = escapeHtml

function updateStatisticsDisplay(stats) {
  // Prevent concurrent updates
  if (statsUpdateInProgress) {
    // Skip update if already in progress, instead of queuing
    return
  }

  statsUpdateInProgress = true

  try {
    const statsEl = document.getElementById('stats')
    if (!statsEl) {
      statsUpdateInProgress = false
      console.error('Statistics element not found');
      return
    }
    clearLocalizedMessage(statsEl)

    currentStatsData = stats && typeof stats === 'object'
      ? JSON.parse(JSON.stringify(stats))
      : null
    if (stats && typeof stats === 'object' && Object.keys(stats).length > 0) {
      let statsHtml = `<h3>${window.I18N.t('stats.generatedFiles')}</h3><table class="stats-table"><tr><th>${window.I18N.t('stats.file')}</th><th>${window.I18N.t('stats.before')}</th><th>${window.I18N.t('stats.after')}</th><th>${window.I18N.t('stats.change')}</th><th>${window.I18N.t('stats.diff')}</th><th>${window.I18N.t('stats.action')}</th></tr>`

      // Sort files for consistent display order
      const sortedStats = Object.entries(stats)
        .filter(([fname]) => !["completeness_report.json", "partial_report.json", "unknown_report.json"].includes(fname))
        .sort(([a], [b]) => a.localeCompare(b))

      for (const [fname, stat] of sortedStats) {
        // Validate statistics data
        const before = typeof stat.before === 'number' ? stat.before : 0
        const after = typeof stat.after === 'number' ? stat.after : 0
        const delta = typeof stat.delta === 'number' ? stat.delta : (after - before)
        const added = typeof stat.added === 'number' ? stat.added : 0
        const removed = typeof stat.removed === 'number' ? stat.removed : 0

        const deltaClass = delta > 0 ? 'positive' : delta < 0 ? 'negative' : 'neutral'
        const deltaStr = delta >= 0 ? `+${delta}` : `${delta}`

        // Detailed diff info
        let diffHtml = ''
        if (added > 0) diffHtml += `<span class="badge success" style="margin-right:5px">+${added}</span>`
        if (removed > 0) diffHtml += `<span class="badge error">-${removed}</span>`
        if (added === 0 && removed === 0) diffHtml = '<span class="neutral">-</span>'

        // Escape backslashes for HTML onclick attribute (double escape needed)
        const escapedFname = fname.replace(/\\/g, '\\\\')
        const isReport = fname.endsWith('unknown_report.json') || fname.endsWith('partial_report.json') || fname.endsWith('completeness_report.json')
        const actions = [
          `<button onclick="previewFile('${escapedFname}')">${window.I18N.t('common.preview')}</button>`
        ]
        if (isReport) {
          actions.push(`<button onclick="downloadReport('${escapedFname}')">${window.I18N.t('common.download')}</button>`)
          actions.push(`<button onclick="copyReport('${escapedFname}')">${window.I18N.t('common.copy')}</button>`)
        }

        statsHtml += `<tr>
          <td>${escapeHtml(fname)}</td>
          <td>${before}</td>
          <td>${after}</td>
          <td class="${deltaClass}">${deltaStr}</td>
          <td>${diffHtml}</td>
          <td>${actions.join(' ')}</td>
        </tr>`
      }

      statsHtml += '</table>'
      statsEl.innerHTML = statsHtml

      // Store for consistency checks
      // Render expert panel (reports) when enabled
      renderExpertPanel(stats)


    } else {
      setLocalizedMessage(statsEl, 'stats.noData')
      currentStatsData = null
    }
  } catch (error) {
    console.error('Error updating statistics display:', error)
    const statsEl = document.getElementById('stats')
    if (statsEl) {
      statsEl.innerHTML = `<p class="error">${window.I18N.t('stats.displayError', { error: escapeHtml(error.message) })}</p>`
    }
  } finally {
    // Use setTimeout to ensure the flag is reset after rendering completes
    setTimeout(() => {
      statsUpdateInProgress = false
    }, 0)
  }
}

function showReportDialog(reportKey) {
  const dialog = document.getElementById('summaryDialog')
  const content = document.getElementById('summaryDialogContent')
  if (!dialog || !content) return
  if (!currentStatsData) {
    setLocalizedMessage(content, 'reports.noData', {}, 'muted')
    currentReportData = null
    currentReportError = null
    dialog.showModal()
    return
  }
  const reportStat = currentStatsData[reportKey]
  const reportPath = (reportStat && (reportStat.staged_path || reportStat.real_path)) || resolvePreviewPath(reportKey)
  currentReportData = null
  currentReportError = null
  setLocalizedMessage(content, 'reports.loading', {}, 'muted')
  dialog.showModal()

  apiFetch(`/api/file/preview?path=${encodeURIComponent(reportPath)}&job_id=${currentJobId}`, { credentials: 'include' })
    .then((res) => {
      if (!res.ok) throw new Error(`Preview API error ${res.status}`)
      return res.json()
    })
    .then((data) => {
      let report = null
      try {
        report = JSON.parse(data.content || '{}')
      } catch (e) {
        currentReportError = 'reports.invalidJson'
        renderReportContent()
        return
      }
      currentReportData = report
      clearLocalizedMessage(content)
      renderReportContent()
    })
    .catch((e) => {
      currentReportError = e.message
      clearLocalizedMessage(content)
      renderReportContent()
    })
}

function renderReportContent() {
  const content = document.getElementById('summaryDialogContent')
  if (!content) return
  if (currentReportError) {
    const errorText = currentReportError.startsWith('reports.')
      ? window.I18N.t(currentReportError)
      : currentReportError
    content.innerHTML = `<div class="error">${escapeHtml(errorText)}</div>`
    return
  }
  if (!currentReportData) return
  const req = currentReportData.missing_required || []
  const rec = currentReportData.recommended_missing || []
  if (req.length || rec.length) {
    const renderList = (items, title) => {
      if (!items.length) return ''
      const rows = items.map(entry => {
        const line = escapeHtml(entry.line || '')
        return `<li><code>${escapeHtml(entry.kind || '')}</code> ${escapeHtml(entry.reason || '')} — ${line}</li>`
      }).join('')
      return `<div class="summary-block"><strong>${title}</strong><ul>${rows}</ul></div>`
    }
    content.innerHTML = `
      <div class="summary-counts">
        <span class="badge ${req.length ? 'error' : 'success'}">${window.I18N.t('reports.requiredMissing', { count: req.length })}</span>
        <span class="badge ${rec.length ? 'warning' : 'success'}">${window.I18N.t('reports.recommendedMissing', { count: rec.length })}</span>
      </div>
      ${renderList(req, window.I18N.t('reports.missingRequired'))}
      ${renderList(rec, window.I18N.t('reports.recommended'))}
    `
    return
  }
  content.innerHTML = `<pre class="preview-content">${escapeHtml(JSON.stringify(currentReportData, null, 2))}</pre>`
}
window.updateStatisticsDisplay = updateStatisticsDisplay



// Configuration Management
let currentConfig = {}
let gatewayState = null
let gatewayStateError = null
let gatewayStateLoaded = false
let gatewayActionError = null
let loadedOutputFormat = 'legacy'
let installedOpenhabVersion = null
const DEFAULT_YAML_THINGS_PATH = 'openhab/yaml/knx.yaml'

function modelOutputPath(format, config = currentConfig) {
  return format === 'yaml'
    ? (config.yaml_path || DEFAULT_YAML_THINGS_PATH)
    : [
        config.items_path || 'openhab/items/knx.items',
        config.things_path || 'openhab/things/knx.things',
        config.sitemaps_path || 'openhab/sitemaps/knx.sitemap'
      ].join(', ')
}

function setGatewayActionMessage(key, params = {}, className = null) {
  gatewayActionError = null
  setLocalizedMessage(document.getElementById('gateway-action-status'), key, params, className)
}

function renderGatewayActionError() {
  const status = document.getElementById('gateway-action-status')
  if (!status || !gatewayActionError) return

  const message = gatewayActionError.message
  const translated = message ? window.I18N.translateMessage(message) : message
  const detail = translated || window.I18N.t(gatewayActionError.fallbackKey)
  setLocalizedMessage(status, 'gateway.action.error', { error: detail }, 'status-message error')
}

function showGatewayActionError(error, fallbackKey) {
  gatewayActionError = {
    message: error.message || String(error),
    fallbackKey
  }
  renderGatewayActionError()
}

function renderGatewayState() {
  const stateElement = document.getElementById('gateway-file-state')
  if (!stateElement) return

  if (!gatewayStateLoaded) {
    setLocalizedMessage(stateElement, 'gateway.loadingState')
    return
  }

  if (gatewayStateError) {
    const error = window.I18N.translateMessage(gatewayStateError)
    setLocalizedMessage(stateElement, 'gateway.stateUnavailable', { error })
    return
  }

  const state = gatewayState || {}
  setLocalizedMessage(stateElement, 'gateway.state', {
    format: String(state.things_format || 'KNX').toUpperCase(),
    path: state.managed_path || window.I18N.t('gateway.state.unknownPath'),
    mode: state.gateway_mode || window.I18N.t('gateway.state.unknownMode'),
    address: state.gateway_ip || window.I18N.t('gateway.state.notConfigured'),
    detected: state.detected_gateway_ip || window.I18N.t('gateway.state.noEtsIp')
  })
}

function updateGatewayFormatControls() {
  const formatSelect = document.getElementById('conf-output-format')
  if (!formatSelect) return

  const selectedFormat = formatSelect.value || 'legacy'
  const yamlPathGroup = document.getElementById('yaml-path-group')
  const legacyPaths = document.getElementById('legacy-model-paths')
  const migrationPreview = document.getElementById('gateway-migration-preview')
  const warning = document.getElementById('gateway-format-warning')
  const yamlPath = document.getElementById('conf-yaml-path')
  const reprocessButton = document.getElementById('save-reprocess-config')

  if (!yamlPath.value) yamlPath.value = DEFAULT_YAML_THINGS_PATH
  const useYaml = selectedFormat === 'yaml'
  yamlPathGroup.hidden = !useYaml
  legacyPaths.hidden = useYaml

  const installedVersion = String(installedOpenhabVersion || '')
  const versionMatch = installedVersion.match(/^(\d+)\.(\d+)/)
  const versionAtLeast52 = Boolean(
    versionMatch
      && (Number(versionMatch[1]) > 5
        || (Number(versionMatch[1]) === 5 && Number(versionMatch[2]) >= 2))
  )
  const knownUnsupported = useYaml && versionMatch && !versionAtLeast52
  if (knownUnsupported) {
    setLocalizedMessage(warning, 'gateway.format.unsupported', { version: installedVersion })
    warning.style.display = ''
  } else if (useYaml && !versionMatch) {
    setLocalizedMessage(warning, 'gateway.format.unknown')
    warning.style.display = ''
  } else {
    clearLocalizedMessage(warning)
    warning.textContent = ''
    warning.style.display = 'none'
  }
  if (reprocessButton) reprocessButton.disabled = Boolean(knownUnsupported)

  const deployedFormat = gatewayState?.things_format === 'yaml'
    ? 'yaml'
    : (gatewayState?.things_format === 'dsl' ? 'legacy' : loadedOutputFormat)
  if (deployedFormat !== selectedFormat) {
    document.getElementById('gateway-migration-from').textContent = gatewayState?.managed_path
      || modelOutputPath(deployedFormat)
    document.getElementById('gateway-migration-to').textContent = modelOutputPath(selectedFormat, {
      ...currentConfig,
      yaml_path: yamlPath.value.trim() || DEFAULT_YAML_THINGS_PATH,
      things_path: document.getElementById('conf-things-path').value,
      items_path: document.getElementById('conf-items-path').value,
      sitemaps_path: document.getElementById('conf-sitemaps-path').value
    })
    migrationPreview.style.display = ''
  } else {
    migrationPreview.style.display = 'none'
  }
}

function updateOutputPathVisibility() {
  updateGatewayFormatControls()
}

async function loadOpenhabVersion() {
  try {
    const response = await apiFetch('/api/service/openhab/version')
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const data = await response.json()
    installedOpenhabVersion = data.installed || null
  } catch (error) {
    console.warn('Could not determine installed OpenHAB version:', error)
    installedOpenhabVersion = null
  }
  updateGatewayFormatControls()
  updateGatewayLiveActionControls()
}

function updateGatewayLiveActionControls() {
  const applyButton = document.getElementById('gateway-apply-ip')
  const resetButton = document.getElementById('gateway-reset-ip')
  const undoButton = document.getElementById('gateway-undo-ip')
  const warning = document.getElementById('gateway-live-warning')
  if (!applyButton || !resetButton || !undoButton || !warning) return

  const targetFormat = gatewayState?.things_format
  const hasDeployedTarget = ['dsl', 'yaml'].includes(targetFormat)
    && typeof gatewayState?.managed_path === 'string'
    && gatewayState.managed_path.trim() !== ''
  const version = String(installedOpenhabVersion || '')
  const versionMatch = version.match(/^(\d+)\.(\d+)/)
  const versionAtLeast52 = Boolean(
    versionMatch
      && (Number(versionMatch[1]) > 5
        || (Number(versionMatch[1]) === 5 && Number(versionMatch[2]) >= 2))
  )
  const yamlCompatible = targetFormat !== 'yaml'
    || versionAtLeast52

  if (!hasDeployedTarget) {
    setLocalizedMessage(warning, 'gateway.live.noTarget')
    warning.style.display = ''
  } else if (!yamlCompatible) {
    setLocalizedMessage(
      warning,
      versionMatch ? 'gateway.live.yamlUnsupported' : 'gateway.live.yamlUnknown',
      versionMatch ? { version } : {}
    )
    warning.style.display = ''
  } else {
    clearLocalizedMessage(warning)
    warning.textContent = ''
    warning.style.display = 'none'
  }

  const actionsBlocked = !hasDeployedTarget || !yamlCompatible
  applyButton.disabled = actionsBlocked
  resetButton.disabled = actionsBlocked || !gatewayState?.reset_available
  undoButton.disabled = actionsBlocked || !gatewayState?.undo_available
}

async function loadGatewayState() {
  try {
    const response = await apiFetch('/api/gateway/state')
    const data = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
    gatewayState = data
    gatewayStateError = null
  } catch (error) {
    gatewayState = null
    gatewayStateError = error.message || String(error)
  }
  gatewayStateLoaded = true
  renderGatewayState()
  updateGatewayFormatControls()
  updateGatewayLiveActionControls()
}

async function applyGatewayIpLive() {
  const ipAddress = document.getElementById('conf-gateway-ip').value.trim()
  if (!ipAddress) {
    setGatewayActionMessage('gateway.apply.emptyIp', {}, 'status-message error')
    return
  }
  if (!window.confirm(window.I18N.t('gateway.apply.confirm'))) return

  setGatewayActionMessage('gateway.apply.updating')
  try {
    const response = await apiFetch('/api/gateway/ip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ip_address: ipAddress })
    })
    const result = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`)
    const savedOverride = typeof result.saved_override === 'string'
      ? result.saved_override
      : ipAddress
    document.getElementById('conf-gateway-ip').value = savedOverride
    currentConfig.devices = currentConfig.devices || {}
    currentConfig.devices.gateway = {
      ...(currentConfig.devices.gateway || {}),
      ip_address: savedOverride
    }
    setGatewayActionMessage('gateway.action.updated', {}, 'status-message success')
    await loadGatewayState()
  } catch (error) {
    showGatewayActionError(error, 'gateway.error.applyFailed')
  }
}

async function restoreGatewayIp() {
  if (!gatewayState?.reset_available) return
  if (!window.confirm(window.I18N.t('gateway.restore.confirm'))) return

  setGatewayActionMessage('gateway.restore.restoring')
  try {
    const response = await apiFetch('/api/gateway/ip/reset', { method: 'POST' })
    const result = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`)
    document.getElementById('conf-gateway-ip').value = ''
    currentConfig.devices = currentConfig.devices || {}
    currentConfig.devices.gateway = { ...(currentConfig.devices.gateway || {}), ip_address: '' }
    setGatewayActionMessage('gateway.action.updated', {}, 'status-message success')
    await loadGatewayState()
  } catch (error) {
    showGatewayActionError(error, 'gateway.error.resetFailed')
  }
}

async function undoGatewayIpLive() {
  if (!gatewayState?.undo_available) return
  if (!window.confirm(window.I18N.t('gateway.undo.confirm'))) return

  setGatewayActionMessage('gateway.undo.undoing')
  try {
    const response = await apiFetch('/api/gateway/ip/undo', { method: 'POST' })
    const result = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`)
    const override = result.saved_override || ''
    document.getElementById('conf-gateway-ip').value = override
    currentConfig.devices = currentConfig.devices || {}
    currentConfig.devices.gateway = { ...(currentConfig.devices.gateway || {}), ip_address: override }
    setGatewayActionMessage('gateway.action.restored', {}, 'status-message success')
    await loadGatewayState()
  } catch (error) {
    showGatewayActionError(error, 'gateway.error.undoFailed')
  }
}

function switchTab(tabId) {
  // Hide all tabs
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'))
  document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'))

  // Show selected tab
  document.getElementById(`tab-${tabId}`).classList.add('active')
  // Activate button
  const btn = Array.from(document.querySelectorAll('.tab-btn')).find(b => b.onclick.toString().includes(tabId))
  if (btn) btn.classList.add('active')
}
window.showReportDialog = showReportDialog


async function loadConfig() {
  const configStatus = document.getElementById('configStatus')

  try {
    setLocalizedMessage(configStatus, 'config.loading')

    const res = await apiFetch('/api/config')
    if (!res.ok) {
      const errorData = await res.json().catch(() => null)
      if (!errorData) {
        setLocalizedMessage(configStatus, 'config.loadError', {
          error: { i18nKey: 'common.unknownError' }
        }, 'status-message error')
        return
      }
      throw new Error(errorData.error || `HTTP ${res.status}`)
    }

    currentConfig = await res.json()

    // Ensure required config sections exist
    if (!currentConfig.general) currentConfig.general = {}
    if (!currentConfig.devices) currentConfig.devices = {}
    if (!currentConfig.datapoint_mappings) currentConfig.datapoint_mappings = {}
    if (!currentConfig.defines) currentConfig.defines = {}
    if (!currentConfig.regexpattern) currentConfig.regexpattern = {}

    // Populate General Tab
    // ETS export path removed
    document.getElementById('conf-output-format').value = currentConfig.output_format || 'legacy'
    updateOutputPathVisibility()
    document.getElementById('conf-yaml-path').value = currentConfig.yaml_path || 'openhab/yaml/knx.yaml'
    document.getElementById('conf-items-path').value = currentConfig.items_path || ''
    document.getElementById('conf-things-path').value = currentConfig.things_path || ''
    document.getElementById('conf-sitemaps-path').value = currentConfig.sitemaps_path || ''
    document.getElementById('conf-influx-path').value = currentConfig.influx_path || ''
    document.getElementById('conf-fenster-path').value = currentConfig.fenster_path || ''

    const gen = currentConfig.general || {}
    document.getElementById('conf-floor-asis').checked = gen.FloorNameAsItIs || false
    document.getElementById('conf-floor-desc').checked = gen.FloorNameFromDescription || false
    document.getElementById('conf-room-asis').checked = gen.RoomNameAsItIs || false
    document.getElementById('conf-room-desc').checked = gen.RoomNameFromDescription || false
    document.getElementById('conf-add-missing').checked = gen.addMissingItems || false
    document.getElementById('conf-auto-place').checked = gen.auto_place_unknown || false
    document.getElementById('conf-unknown-floor').value = gen.unknown_floorname || 'unknown'
    document.getElementById('conf-unknown-room').value = gen.unknown_roomname || 'unknown'
    document.getElementById('conf-central-keyword').value = gen.central_function_keyword || 'zentral'
    document.getElementById('conf-central-group').value = gen.central_function_group || 'Base'
    document.getElementById('conf-notification-sensor-keyword').value = gen.notification_sensor_keyword || 'Melden/Sensor'
    const homekitMode = gen.homekit_enabled
    let selectedHomekitMode = 'ets'
    if (typeof homekitMode === 'boolean') {
      selectedHomekitMode = homekitMode ? 'enabled' : 'disabled'
    } else if (typeof homekitMode === 'string') {
      const normalizedHomekitMode = homekitMode.trim().toLowerCase()
      if (['yes', 'true', 't', '1'].includes(normalizedHomekitMode)) {
        selectedHomekitMode = 'enabled'
      } else if (['no', 'false', 'f', '0'].includes(normalizedHomekitMode)) {
        selectedHomekitMode = 'disabled'
      }
    }
    const homekitModeInput = document.querySelector(`input[name="conf-homekit-mode"][value="${selectedHomekitMode}"]`)
    if (homekitModeInput) homekitModeInput.checked = true
    document.getElementById('conf-homekit-bridges').value = gen.homekit_bridge_count ?? 1
    document.getElementById('conf-homekit-extents').checked = configBoolean(
      gen.homekit_rollershutter_sendUpDownForExtents,
      true
    )
    document.getElementById('conf-homekit-stop').checked = configBoolean(
      gen.homekit_rollershutter_stop,
      false
    )
    document.getElementById('conf-homekit-stop-same').checked = configBoolean(
      gen.homekit_rollershutter_stopSameDirection,
      false
    )

    // Populate Devices Tab
    const dev = currentConfig.devices || {}
    const gw = dev.gateway || {}
    document.getElementById('conf-gateway-names').value = (gw.hardware_name || []).join(', ')
    document.getElementById('conf-gateway-ip').value = gw.ip_address || ''
    loadedOutputFormat = currentConfig.output_format || 'legacy'

    updateGatewayFormatControls()
    await Promise.all([loadGatewayState(), loadOpenhabVersion()])

    // Populate Mappings Tab
    renderMappingsTable(currentConfig.datapoint_mappings || {})

    // Populate Definitions Tab
    renderDefinitions(currentConfig.defines || {})

    // Populate Advanced Tab
    renderRegexSettings(currentConfig.regexpattern || {})

    // Keep settings collapsed by default
    setLocalizedMessage(configStatus, 'config.loaded', {}, 'status-message success')
  } catch (e) {
    console.error('Error loading configuration:', e)
    setLocalizedMessage(configStatus, 'config.loadError', {
      error: e.message || window.I18N.t('config.loadFailed')
    }, 'status-message error')
  }

}

function renderMappingsTable(mappings) {
  const tbody = document.querySelector('#mappingsTable tbody')
  tbody.innerHTML = ''

  // Sort by key
  const sortedKeys = Object.keys(mappings).sort()

  sortedKeys.forEach(key => {
    const m = mappings[key]
    const tr = document.createElement('tr')
    tr.dataset.key = key

    tr.innerHTML = `
      <td>${key}</td>
      <td><input type="text" class="map-input" data-field="ga_prefix" value="${m.ga_prefix || ''}"></td>
      <td><input type="text" class="map-input" data-field="item_type" value="${m.item_type || ''}"></td>
      <td><input type="text" class="map-input" data-field="semantic_info" value="${escapeHtml(m.semantic_info || '')}"></td>
      <td>
        <button onclick="deleteMapping('${key}')" class="btn-icon" title="${window.I18N.t('common.delete')}" data-i18n-title="common.delete">🗑️</button>
      </td>
    `
    tbody.appendChild(tr)
  })

  // Add debounced search for mappings to improve performance
  let searchTimeout = null;
  const searchInput = document.getElementById('mappingSearch');
  if (searchInput) {
    searchInput.addEventListener('input', function () {
      if (searchTimeout) {
        clearTimeout(searchTimeout);
      }
      searchTimeout = setTimeout(filterMappings, 300); // 300ms delay
    });
  }
}

function filterMappings() {
  const term = document.getElementById('mappingSearch').value.toLowerCase()
  const rows = document.querySelectorAll('#mappingsTable tbody tr')

  rows.forEach(row => {
    const text = row.innerText.toLowerCase()
    const inputs = Array.from(row.querySelectorAll('input')).map(i => i.value.toLowerCase()).join(' ')
    if (text.includes(term) || inputs.includes(term)) {
      row.style.display = ''
    } else {
      row.style.display = 'none'
    }
  })
}

function renderDefinitions(defines) {
  const container = document.getElementById('definitions-accordion')
  container.innerHTML = ''

  Object.entries(defines).forEach(([key, value]) => {
    if (key === 'drop_words') return // Handle separately if needed

    const details = document.createElement('details')
    const summary = document.createElement('summary')
    summary.textContent = key
    details.appendChild(summary)

    const content = document.createElement('div')
    content.className = 'accordion-content'

    // Simple JSON editor for now for complex objects
    const textarea = document.createElement('textarea')
    textarea.className = 'json-editor'
    textarea.rows = 10
    textarea.value = JSON.stringify(value, null, 2)
    textarea.dataset.defineKey = key

    content.appendChild(textarea)
    details.appendChild(content)
    container.appendChild(details)
  })
}

function renderRegexSettings(patterns) {
  const container = document.getElementById('regex-container')
  container.innerHTML = ''

  Object.entries(patterns).forEach(([key, value]) => {
    const div = document.createElement('div')
    div.className = 'form-group'
    div.innerHTML = `
      <label>${key}</label>
      <input type="text" class="form-control regex-input" data-key="${key}" value="${escapeHtml(value)}">
    `
    container.appendChild(div)
  })
}

async function homekitBridgeRequest(count = null) {
  const message = document.getElementById('homekit-bridge-message')
  const buttons = ['homekit-bridge-status', 'homekit-bridge-setup'].map(id => document.getElementById(id))
  buttons.forEach(button => { button.disabled = true })
  setLocalizedMessage(message, 'settings.homekitWorking')
  try {
    const response = await apiFetch('/api/homekit/bridges', count === null ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ count })
    })
    const result = await response.json().catch(() => ({}))
    if (!response.ok) {
      const code = ['setup_required', 'invalid_count', 'not_verified', 'conflict', 'busy'].includes(result.code)
        ? result.code : 'unavailable'
      setLocalizedMessage(message, `settings.homekitError.${code}`, {}, 'status-message error')
      return null
    }
    return result
  } catch (error) {
    setLocalizedMessage(message, 'settings.homekitError.unavailable', {}, 'status-message error')
    return null
  } finally {
    buttons.forEach(button => { button.disabled = false })
  }
}

async function checkHomekitBridges() {
  const result = await homekitBridgeRequest()
  if (result) setLocalizedMessage(document.getElementById('homekit-bridge-message'), 'settings.homekitChecked', {
    count: result.configured_count, first: result.first_port, last: result.last_port
  }, 'status-message success')
}

async function setupHomekitBridges() {
  const input = document.getElementById('conf-homekit-bridges')
  const count = Number(input.value)
  const message = document.getElementById('homekit-bridge-message')
  if (!input.reportValidity() || !Number.isSafeInteger(count) || count < 1) {
    setLocalizedMessage(message, 'settings.homekitBridgesInvalid', {}, 'status-message error')
    return
  }
  const result = await homekitBridgeRequest(count)
  if (!result) return
  const buttons = ['homekit-bridge-status', 'homekit-bridge-setup'].map(id => document.getElementById(id))
  buttons.forEach(button => { button.disabled = true })
  // Persist/verify the native file first. Keep its additive count if saving
  // generator settings fails; decreasing it could remove an Apple Home pairing.
  const saved = await saveConfig(false)
  buttons.forEach(button => { button.disabled = false })
  setLocalizedMessage(message, saved ? 'settings.homekitSetupDone' : 'settings.homekitSetupSaveFailed', {
    count: result.configured_count, first: result.first_port, last: result.last_port
  }, saved ? 'status-message success' : 'status-message error')
}

async function saveConfig(reprocess = false) {
  const configStatus = document.getElementById('configStatus')

  try {
    const bridgeInput = document.getElementById('conf-homekit-bridges')
    const homekitBridgeCount = Number(bridgeInput.value)
    if (!bridgeInput.reportValidity() || !Number.isSafeInteger(homekitBridgeCount) || homekitBridgeCount < 1) {
      setLocalizedMessage(configStatus, 'settings.homekitBridgesInvalid', {}, 'status-message error')
      return
    }
    const selectedOutputFormat = document.getElementById('conf-output-format').value || 'legacy'
    const versionMatch = String(installedOpenhabVersion || '').match(/^(\d+)\.(\d+)/)
    const versionAtLeast52 = Boolean(
      versionMatch
        && (Number(versionMatch[1]) > 5
          || (Number(versionMatch[1]) === 5 && Number(versionMatch[2]) >= 2))
    )
    if (reprocess && selectedOutputFormat === 'yaml' && versionMatch && !versionAtLeast52) {
      setLocalizedMessage(configStatus, 'gateway.format.requires52', {}, 'status-message error')
      return
    }
    const deployedFormat = gatewayState?.things_format === 'yaml'
      ? 'yaml'
      : (gatewayState?.things_format === 'dsl' ? 'legacy' : loadedOutputFormat)
    if (reprocess && selectedOutputFormat !== deployedFormat) {
      const oldPath = gatewayState?.managed_path || modelOutputPath(deployedFormat)
      const newPath = modelOutputPath(selectedOutputFormat, {
        ...currentConfig,
        yaml_path: document.getElementById('conf-yaml-path').value.trim() || DEFAULT_YAML_THINGS_PATH,
        things_path: document.getElementById('conf-things-path').value,
        items_path: document.getElementById('conf-items-path').value,
        sitemaps_path: document.getElementById('conf-sitemaps-path').value
      })
      const confirmed = window.confirm(
        window.I18N.t('gateway.migration.confirm', { oldPath, newPath })
      )
      if (!confirmed) return
    }

    setLocalizedMessage(configStatus, 'config.saving')

    // Gather data from UI
    const newConfig = { ...currentConfig }

    // General
    // ETS export path removed
    newConfig.output_format = selectedOutputFormat
    newConfig.yaml_path = document.getElementById('conf-yaml-path').value.trim() || DEFAULT_YAML_THINGS_PATH
    newConfig.items_path = document.getElementById('conf-items-path').value
    newConfig.things_path = document.getElementById('conf-things-path').value
    newConfig.sitemaps_path = document.getElementById('conf-sitemaps-path').value
    newConfig.influx_path = document.getElementById('conf-influx-path').value
    newConfig.fenster_path = document.getElementById('conf-fenster-path').value
    delete newConfig.things_format

    newConfig.general = {
      ...(newConfig.general || {}),
      FloorNameAsItIs: document.getElementById('conf-floor-asis').checked,
      FloorNameFromDescription: document.getElementById('conf-floor-desc').checked,
      RoomNameAsItIs: document.getElementById('conf-room-asis').checked,
      RoomNameFromDescription: document.getElementById('conf-room-desc').checked,
      addMissingItems: document.getElementById('conf-add-missing').checked,
      auto_place_unknown: document.getElementById('conf-auto-place').checked,
      unknown_floorname: document.getElementById('conf-unknown-floor').value,
      unknown_roomname: document.getElementById('conf-unknown-room').value,
      central_function_keyword: document.getElementById('conf-central-keyword').value,
      central_function_group: document.getElementById('conf-central-group').value,
      notification_sensor_keyword: document.getElementById('conf-notification-sensor-keyword').value,
      item_Floor_nameshort_prefix: currentConfig.general?.item_Floor_nameshort_prefix || "=",
      item_Room_nameshort_prefix: currentConfig.general?.item_Room_nameshort_prefix || "+"
    }
    const selectedHomekitMode = document.querySelector('input[name="conf-homekit-mode"]:checked')?.value || 'ets'
    if (selectedHomekitMode === 'ets') {
      delete newConfig.general.homekit_enabled
    } else {
      newConfig.general.homekit_enabled = selectedHomekitMode === 'enabled'
    }
    newConfig.general.homekit_rollershutter_sendUpDownForExtents = document.getElementById('conf-homekit-extents').checked
    newConfig.general.homekit_rollershutter_stop = document.getElementById('conf-homekit-stop').checked
    newConfig.general.homekit_rollershutter_stopSameDirection = document.getElementById('conf-homekit-stop-same').checked
    newConfig.general.homekit_bridge_count = homekitBridgeCount

    // Devices
    const gwNames = document.getElementById('conf-gateway-names').value.split(',').map(s => s.trim()).filter(s => s)
    const gatewayIp = document.getElementById('conf-gateway-ip').value.trim()
    newConfig.devices = {
      ...(newConfig.devices || {}),
      gateway: {
        ...(newConfig.devices?.gateway || {}),
        hardware_name: gwNames,
        ip_address: gatewayIp
      }
    }

    // Mappings
    const rows = document.querySelectorAll('#mappingsTable tbody tr')
    rows.forEach(row => {
      const key = row.dataset.key
      if (newConfig.datapoint_mappings[key]) {
        newConfig.datapoint_mappings[key].ga_prefix = row.querySelector('[data-field="ga_prefix"]').value
        newConfig.datapoint_mappings[key].item_type = row.querySelector('[data-field="item_type"]').value
        newConfig.datapoint_mappings[key].semantic_info = row.querySelector('[data-field="semantic_info"]').value
      }
    })

    // Definitions (JSON parsing)
    document.querySelectorAll('.json-editor').forEach(el => {
      try {
        newConfig.defines[el.dataset.defineKey] = JSON.parse(el.value)
      } catch (e) {
        console.error(`Invalid JSON for ${el.dataset.defineKey}`)
      }
    })

    // Regex
    document.querySelectorAll('.regex-input').forEach(el => {
      newConfig.regexpattern[el.dataset.key] = el.value
    })

    // Save to backend
    const res = await apiFetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(newConfig)
    })

    if (!res.ok) {
      setLocalizedMessage(configStatus, 'config.saveFailed', {}, 'status-message error')
      return
    }

    currentConfig = newConfig
    await loadGatewayState()
    setLocalizedMessage(configStatus, 'config.saved', {}, 'status-message success')
    // Reprocess if requested
    if (reprocess) {
      if (!currentJobId) {
        alert(window.I18N.t('config.noJob'))
        return
      }

      setLocalizedMessage(configStatus, 'config.reprocessing')
      try {
        const rerunRes = await apiFetch(`/api/job/${currentJobId}/rerun`, { method: 'POST' })

        if (!rerunRes.ok) {
          const errorData = await rerunRes.json().catch(() => null)
          if (!errorData) {
            setLocalizedMessage(configStatus, 'config.reprocessFailed', {
              error: { i18nKey: 'common.unknownError' }
            }, 'status-message error')
            return
          }
          throw new Error(errorData.error || `HTTP ${rerunRes.status}`)
        }

        const newJob = await rerunRes.json()
        setLocalizedMessage(configStatus, 'config.reprocessStarted', {
          id: newJob.id.substring(0, 8)
        }, 'status-message success')

        // Refresh jobs list and show details of new job
        await refreshJobs()
        showJobDetail(newJob.id)

        // Scroll to top
        document.getElementById('detail-section').scrollIntoView({ behavior: 'smooth' })
      } catch (reprocessError) {
        console.error('Reprocessing error:', reprocessError);
        setLocalizedMessage(configStatus, 'config.reprocessFailed', {
          error: reprocessError.message
        }, 'status-message error')
      }
    }

    return true
  } catch (e) {
    console.error('Error saving configuration:', e);
    setLocalizedMessage(configStatus, 'config.saveError', {
      error: e.message || window.I18N.t('config.saveFailed')
    }, 'status-message error')
  }

}

// Project Preview
let currentPreviewMetadata = null
let currentBuildingPreview = null

async function previewProject() {
  const fileInput = document.getElementById('fileInput')
  const passwordInput = document.getElementById('passwordInput')
  const statusEl = document.getElementById('status')
  const previewSection = document.getElementById('preview-section')

  const f = fileInput.files[0]
  if (!f) {
    alert(window.I18N.t('upload.selectFile'))
    return
  }

  const fd = new FormData()
  fd.append('file', f)
  const pwd = passwordInput.value
  if (pwd) {
    fd.append('password', pwd)
  }

  setLocalizedMessage(statusEl, 'preview.parseProject', {}, 'status-message')

  try {
    const res = await apiFetch('/api/project/preview', { method: 'POST', body: fd })
    if (!res.ok) {
      const error = await res.json()
      throw new Error(error.error || 'Preview failed')
    }
    const preview = await res.json()

    currentPreviewMetadata = preview.metadata
    displayBuildingPreview(preview)

    // Show preview section
    previewSection.style.display = 'block'

    setLocalizedMessage(statusEl, 'preview.projectLoaded', {}, 'status-message success')

    // Scroll to preview
    previewSection.scrollIntoView({ behavior: 'smooth' })
  } catch (e) {
    setLocalizedMessage(statusEl, 'preview.error', { error: e.message }, 'status-message error')
  }
}

function displayBuildingPreview(preview) {
  const metadataEl = document.getElementById('previewMetadata')
  const treeEl = document.getElementById('buildingTree')
  const expandedNodeKeys = new Set()
  if (preview === currentBuildingPreview) {
    treeEl.querySelectorAll('.tree-node').forEach(node => {
      const header = node.querySelector(':scope > .tree-node-header[data-tree-key]')
      const children = node.querySelector(':scope > .tree-children')
      if (header && children && children.style.display !== 'none') {
        expandedNodeKeys.add(header.dataset.treeKey)
      }
    })
  }
  currentBuildingPreview = preview

  // Display metadata
  let metadataHtml = '<div class="metadata-cards">'
  if (preview.metadata.project_name) {
    metadataHtml += `<div class="metadata-card"><strong>${window.I18N.t('preview.project')}</strong> ${escapeHtml(preview.metadata.project_name)}</div>`
  }
  if (preview.metadata.gateway_ip) {
    metadataHtml += `<div class="metadata-card"><strong>${window.I18N.t('preview.gatewayIp')}</strong> ${escapeHtml(preview.metadata.gateway_ip)}</div>`
  } else {
    metadataHtml += `<div class="metadata-card gateway-missing"><strong>${window.I18N.t('preview.gatewayIp')}</strong> <span class="missing">${window.I18N.t('preview.gatewayMissing')}</span></div>`
  }
  metadataHtml += `<div class="metadata-card"><strong>${window.I18N.t('preview.totalAddresses')}</strong> ${preview.metadata.total_addresses}</div>`
  metadataHtml += `<button type="button" id="preview-homekit-settings" class="metadata-card metadata-card-action" aria-controls="tab-homekit">
    <strong>HomeKit</strong>
    <span>${preview.metadata.homekit_enabled ? '✓ ' + window.I18N.t('preview.enabled') : '✗ ' + window.I18N.t('preview.disabled')}</span>
  </button>`
  metadataHtml += `<div class="metadata-card"><strong>Alexa:</strong> ${preview.metadata.alexa_enabled ? '✓ ' + window.I18N.t('preview.enabled') : '✗ ' + window.I18N.t('preview.disabled')}</div>`

  // Check for unknown items in metadata
  if (preview.metadata.unknown_items && preview.metadata.unknown_items.length > 0) {
    metadataHtml += `<div class="metadata-card unknown-items"><strong>${window.I18N.t('preview.unknownItems')}</strong> <span class="highlight">${preview.metadata.unknown_items.length} ${window.I18N.t('preview.found')}</span></div>`
  }

  metadataHtml += '</div>'
  metadataEl.innerHTML = metadataHtml
  metadataEl.querySelector('#preview-homekit-settings').addEventListener('click', () => {
    const settings = document.getElementById('settings-content')
    if (settings.style.display === 'none') toggleSection('settings-content')
    switchTab('homekit')
    const tab = document.getElementById('homekit-tab-button')
    tab.focus({ preventScroll: true })
    tab.scrollIntoView({ block: 'start' })
  })

  // Display building tree
  let treeHtml = preview.buildings.length
    ? ''
    : `<p class="muted">${window.I18N.t('preview.empty')}</p>`
  for (const [buildingIndex, building] of preview.buildings.entries()) {
    const buildingKey = `building-${buildingIndex}`
    treeHtml += `<div class="tree-node building-node">
      <div class="tree-node-header" data-tree-key="${buildingKey}" onclick="toggleTreeNode(this)">
        <span class="tree-icon">▶</span>
        <span class="tree-label">🏢 ${escapeHtml(building.name)}${building.description ? ` (${escapeHtml(building.description)})` : ''}</span>
        <span class="tree-count">${window.I18N.t('preview.floors', { count: building.floors.length })}</span>
      </div>
      <div class="tree-children" style="display:none;">`

    for (const [floorIndex, floor] of building.floors.entries()) {
      const floorKey = `${buildingKey}/floor-${floorIndex}`
      treeHtml += `<div class="tree-node floor-node">
      <div class="tree-node-header" data-tree-key="${floorKey}" onclick="toggleTreeNode(this)">
        <span class="tree-icon">▶</span>
        <span class="tree-label">🏠 ${escapeHtml(floor.name)}${floor.description ? ` (${escapeHtml(floor.description)})` : ''}</span>
        <span class="tree-count">${window.I18N.t('preview.rooms', { count: floor.rooms.length })}</span>
      </div>
      <div class="tree-children" style="display:none;">`

      for (const [roomIndex, room] of floor.rooms.entries()) {
        const roomKey = `${floorKey}/room-${roomIndex}`
        const hasAddresses = room.addresses && room.addresses.length > 0;
        treeHtml += `<div class="tree-node room-node">
        <div class="tree-node-header" data-tree-key="${roomKey}" onclick="toggleTreeNode(this)">
          <span class="tree-icon">${hasAddresses ? '▶' : '•'}</span>
          <span class="tree-label">🚪 ${escapeHtml(room.name)}${room.description ? ` (${escapeHtml(room.description)})` : ''}</span>
          <span class="tree-count">${window.I18N.t('preview.addresses', { count: room.address_count })}, ${window.I18N.t('preview.devices', { count: room.device_count })}</span>
        </div>
        ${hasAddresses ? `
        <div class="tree-children" style="display:none;">
          <div class="room-addresses">
            <div class="address-list">
              ${room.addresses.map(addr => `<div class="address-item">${escapeHtml(addr['Group name'])} (${addr.Address})</div>`).join('')}
            </div>
          </div>
        </div>` : ''}
      </div>`
      }

      treeHtml += `</div></div>`
    }

    treeHtml += `</div></div>`
  }

  treeEl.innerHTML = treeHtml
  const headersByTreeKey = new Map(
    Array.from(treeEl.querySelectorAll('.tree-node-header[data-tree-key]'))
      .map(header => [header.dataset.treeKey, header])
  )
  expandedNodeKeys.forEach(key => {
    const header = headersByTreeKey.get(key)
    const children = header?.parentElement.querySelector(':scope > .tree-children')
    if (children) {
      children.style.display = 'block'
      header.querySelector('.tree-icon').textContent = '▼'
    }
  })
}

function toggleTreeNode(header) {
  const node = header.parentElement
  const children = node.querySelector('.tree-children')
  const icon = header.querySelector('.tree-icon')

  if (children && children.style.display === 'none') {
    children.style.display = 'block'
    icon.textContent = '▼'
  } else if (children) {
    children.style.display = 'none'
    icon.textContent = '▶'
  }
}


function toggleSection(contentId) {
  const content = document.getElementById(contentId)
  const header = content.previousElementSibling
  const icon = header.querySelector('.toggle-icon')

  if (content.style.display === 'none') {
    content.style.display = 'block'
    icon.textContent = '▲'
  } else {
    content.style.display = 'none'
    icon.textContent = '▼'
  }
}

uploadForm.addEventListener('submit', async (e) => {
  e.preventDefault()
  const f = fileInput.files[0]
  if (!f) {
    setLocalizedMessage(statusEl, 'upload.selectFile', {}, 'status-message error')
    return;
  }
  const fd = new FormData()
  fd.append('file', f)
  const pwd = passwordInput.value
  if (pwd) {
    fd.append('password', pwd)
  }

  // Show initial status
  setLocalizedMessage(statusEl, 'upload.uploading', {}, 'status-message')

  try {
    const res = await apiFetch('/api/upload', { method: 'POST', body: fd })
    if (!res.ok) {
      const errorData = await res.json().catch(() => ({ error: 'Upload failed' }))
      throw new Error(errorData.error || `Upload failed: ${res.status}`)
    }
    const job = await res.json()

    setLocalizedMessage(statusEl, 'upload.started', { id: job.id.substring(0, 8) }, 'status-message')

    // Update status to indicate processing has started
    setLocalizedMessage(statusEl, 'upload.processing', { id: job.id.substring(0, 8) }, 'status-message')

    // Refresh jobs list to show the new job
    await refreshJobs()

    // Show job detail view
    showJobDetail(job.id)

    // Initialize log entries
    allLogEntries = []

    // Start listening for events
    startEvents(job.id)

  } catch (e) {
    setLocalizedMessage(statusEl, 'upload.error', { error: e.message }, 'status-message error')
    console.error('Upload error:', e)
  }
})


function startEvents(jobId) {
  // Close any existing event stream
  if (window.eventStreamController) {
    window.eventStreamController.abort(); // Cancel any existing stream
  }

  // Only clear text if no logs loaded yet
  if (allLogEntries.length === 0) {
    setLocalizedMessage(logEl, 'job.waitingEvents')
  }

  // For authenticated servers, use fetch with streaming since EventSource
  // cannot send Authorization headers
  const controller = new AbortController();
  const signal = controller.signal;

  // Store the controller to allow cancellation later
  window.eventStreamController = controller;

  apiFetch(`/api/job/${jobId}/events`, {
    signal: signal,
    headers: {
      'Accept': 'text/event-stream',
      'Cache-Control': 'no-cache'
    }
  })
    .then(response => {
      if (!response.ok || !response.body) {
        throw new Error(`Failed to connect to event stream: ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      function readStream() {
        // Check if the stream has been aborted
        if (controller.signal.aborted) {
          console.log('Stream was aborted');
          return;
        }

        reader.read().then(({ done, value }) => {
          if (done) {
            // Stream is done - job finished
            allLogEntries.push({ level: 'info', text: '[DONE] Job finished' });

            // Final log persistence is now handled by the backend during _run_job

            renderLog();

            // Refresh job details to get final status and stats
            apiFetch(`/api/job/${jobId}`, {
              credentials: 'include'
            })
              .then(r => r.json())
              .then(j => {
                // Ignore a stale stream if the user has opened a different job.
                if (currentJobId !== j.id) return

                // Update status badge in detail view
                const statusBadge = document.querySelector('#jobDetail .badge');
                if (statusBadge) {
                  statusBadge.className = `badge ${j.status}`;
                  statusBadge.textContent = localizedJobStatus(j.status);
                }
                currentJobData = j

                // Update top status banner for final state
                const banner = document.getElementById('status');
                if (banner && currentJobId === j.id && j.status !== 'running') {
                  if (j.status === 'completed') {
                    setLocalizedMessage(banner, 'job.completed', {}, 'status-message success')
                  } else if (j.status === 'failed') {
                    setLocalizedMessage(
                      banner,
                      'job.failed',
                      { error: j.error ? `: ${j.error}` : '' },
                      'status-message error'
                    )
                  }
                }

                // Update statistics table
                updateStatisticsDisplay(j.stats);

                if (j.status === 'completed' && currentJobId === j.id && autoStructureJobId !== j.id) {
                  autoStructureJobId = j.id;
                  loadStructureFromJob(j.id);
                }
              })
              .catch(err => {
                console.error('Failed to refresh job details:', err);
              });

            // Force refresh jobs list to ensure status is updated
            refreshJobs();
            return;
          }

          // Decode the received chunk
          const chunk = decoder.decode(value, { stream: true });
          buffer += chunk;

          // Process complete lines (SSE events are separated by \n\n)
          const lines = buffer.split('\n');
          buffer = lines.pop(); // Keep incomplete line in buffer

          lines.forEach(line => {
            if (line.startsWith('event: done')) {
              // Done event received - this is an alternative to stream closing
              console.log('Job completion event received');
            } else if (line.startsWith('data: ')) {
              try {
                const data = JSON.parse(line.substring(6)); // Remove 'data: ' prefix
                const level = data.level || 'info';
                const timestamp = data.timestamp ?? Date.now()
                let text = '';

                if (data.type === 'stats') {
                  text = `[STATS] ${data.message}`;
                } else if (data.type === 'backup') {
                  text = `[BACKUP] ${data.message}`;
                } else if (data.type === 'status') {
                  text = `[STATUS] ${data.message}`;
                  // If status is completed or failed, we can update the UI immediately
                  if (data.message.includes('completed') || data.message.includes('failed')) {
                    refreshJobs();
                    const banner = document.getElementById('status');
                    if (banner) {
                      if (data.message.includes('completed')) {
                        setLocalizedMessage(banner, 'job.completed', {}, 'status-message success')
                      } else {
                        setLocalizedMessage(
                          banner,
                          'job.failed',
                          { error: '' },
                          'status-message error'
                        )
                      }
                    }

                    // Proactively fetch final job data to update stats and status badges immediately
                    apiFetch(`/api/job/${jobId}`, { credentials: 'include' })
                      .then(r => r.json())
                      .then(j => {
                        // Update status badge in detail view if this is the current job
                        if (currentJobId === j.id) {
                          const statusBadge = document.querySelector('#jobDetail .badge');
                          if (statusBadge) {
                            statusBadge.className = `badge ${j.status}`;
                            statusBadge.textContent = localizedJobStatus(j.status);
                          }
                          currentJobData = j
                          // Update statistics table
                          updateStatisticsDisplay(j.stats);
                        }
                      }).catch(err => console.error('Error fetching final job data:', err));
                  }
                } else if (data.type === 'error') {
                  text = `[ERROR] ${data.message}`;
                } else {
                  const levelStr = level.toUpperCase();
                  text = `[${levelStr}] ${data.message}`;
                }

                allLogEntries.push({ level, text, timestamp });
                renderLog();
              } catch (e) {
                console.error('Error parsing event data:', e);
              }
            }
          });

          // Continue reading if stream is not aborted
          if (!controller.signal.aborted) {
            readStream();
          }
        }).catch(error => {
          if (controller.signal.aborted) {
            console.log('Stream reading was aborted');
            return;
          }
          console.error('Error reading event stream:', error);

          // Retry connection after delay
          setTimeout(() => {
            startEvents(jobId); // Restart the event stream
          }, 2000);
        });
      }

      // Start reading the stream
      readStream();
    })
    .catch(error => {
      if (controller.signal.aborted) {
        console.log('Stream connection was aborted');
        return;
      }
      console.error('Failed to establish event stream connection:', error);

      // Retry connection after delay
      setTimeout(() => {
        startEvents(jobId);
      }, 2000);
    });
}

// Initialize on page load
document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('conf-output-format').addEventListener('change', updateOutputPathVisibility)
  document.getElementById('conf-things-path').addEventListener('input', updateGatewayFormatControls)
  document.getElementById('conf-items-path').addEventListener('input', updateGatewayFormatControls)
  document.getElementById('conf-sitemaps-path').addEventListener('input', updateGatewayFormatControls)
  document.getElementById('conf-yaml-path').addEventListener('input', updateGatewayFormatControls)
  updateOutputPathVisibility()
  document.getElementById('gateway-apply-ip').addEventListener('click', applyGatewayIpLive)
  document.getElementById('gateway-reset-ip').addEventListener('click', restoreGatewayIp)
  document.getElementById('gateway-undo-ip').addEventListener('click', undoGatewayIpLive)
  document.getElementById('refreshPackagesBtn').addEventListener('click', () => startPackageOperation('refresh'))
  refreshJobs()
  refreshServices()
  loadVersion()

  // Set up automatic refresh for jobs - only refresh running jobs periodically
  setInterval(async () => {
    try {
      const res = await apiFetch('/api/jobs', { credentials: 'include' })
      if (res.ok) {
        const jobs = await res.json()
        const runningJobs = jobs.filter(job => job.status === 'running')
        const currentRunningCount = runningJobs.length

        // Refresh if there are running jobs OR if the count just changed (e.g. from 1 to 0)
        if (currentRunningCount > 0 || currentRunningCount !== lastRunningCount) {
          await refreshJobs()
          lastRunningCount = currentRunningCount
        }
      }
    } catch (error) {
      console.error('Error refreshing jobs:', error)
    }
  }, 5000)
  // Check for updates every 5 minutes in background
  setInterval(checkForUpdatesBackground, 5 * 60 * 1000)

  // Load initial configuration
  setTimeout(loadConfig, 1000) // Load config after page is initialized
})

// Version Management Functions
let currentVersionData = null
let latestVersionData = null

function releaseVersionLabel(releaseTag, commitShort, isCurrentVersion = false) {
  if (typeof releaseTag === 'string' && releaseTag.trim() && releaseTag !== 'unknown') {
    return releaseTag
  }
  if (isCurrentVersion && typeof commitShort === 'string' && commitShort && commitShort !== 'unknown') {
    return `Dev · ${commitShort}`
  }
  return window.I18N.t('header.unknown')
}

function renderVersionBadge(versionInfo) {
  const headerVersion = document.getElementById('headerVersion')
  if (!headerVersion) return

  clearLocalizedMessage(headerVersion)
  headerVersion.removeAttribute('data-i18n')
  headerVersion.textContent = releaseVersionLabel(
    versionInfo.release_tag,
    versionInfo.commit_short,
    true
  )
}

async function loadVersion() {
  try {
    const response = await apiFetch('/api/version')
    const data = await response.json()
    currentVersionData = data
    renderVersionBadge(data)

    // Check for updates in background after loading version
    setTimeout(checkForUpdatesBackground, 2000)
  } catch (error) {
    console.error('Failed to load version:', error)
    setLocalizedMessage(document.getElementById('headerVersion'), 'header.unknown')
  }
}
async function checkForUpdatesBackground() {
  try {
    const response = await apiFetch('/api/version/check')
    const data = await response.json()

    if (!data.error && data.update_available) {
      // Show update indicator
      document.getElementById('updateIndicator').style.display = 'inline'
      document.getElementById('versionBadge').classList.add('has-update')
      latestVersionData = data
    } else {
      document.getElementById('updateIndicator').style.display = 'none'
      document.getElementById('versionBadge').classList.remove('has-update')
    }
  } catch (error) {
    console.error('Background update check failed:', error)
  }
}
async function checkForUpdates() {
  try {
    const response = await apiFetch('/api/version/check')
    const data = await response.json()

    if (data.error) {
      alert(window.I18N.t('updates.checkError', { error: data.error }))
      return
    }
    latestVersionData = data

    if (data.update_available) {
      // Show update dialog
      showUpdateDialog(data)
    } else {
      alert(window.I18N.t('updates.latest'))
    }
  } catch (error) {
    console.error('Update check error:', error);
    alert(window.I18N.t('updates.checkFailed', {
      error: error.message || window.I18N.t('common.unknownError')
    }))
  }

}
function renderUpdateDialog(updateData) {
  // Fill in current version
  document.getElementById('dialogCurrentRelease').textContent = releaseVersionLabel(
    updateData.current_release_tag,
    updateData.current_commit,
    true
  )
  document.getElementById('dialogCurrentCommit').textContent = updateData.current_commit
  document.getElementById('dialogCurrentMessage').textContent = updateData.current_message
  const currentDate = new Date(updateData.current_date)
  document.getElementById('dialogCurrentDate').textContent = localizedDateTime(currentDate)

  // Fill in latest stable release
  document.getElementById('dialogLatestRelease').textContent = releaseVersionLabel(
    updateData.latest_release_tag,
    updateData.latest_commit
  )
  document.getElementById('dialogLatestCommit').textContent = updateData.latest_commit
  document.getElementById('dialogLatestMessage').textContent = updateData.latest_message
  document.getElementById('dialogLatestAuthor').textContent = updateData.latest_author
  const latestDate = new Date(updateData.latest_date)
  document.getElementById('dialogLatestDate').textContent = localizedDateTime(latestDate)
}

function showUpdateDialog(updateData) {
  renderUpdateDialog(updateData)

  // Reset status
  document.getElementById('dialogUpdateStatus').style.display = 'none'
  document.getElementById('dialogUpdateBtn').disabled = false

  // Show dialog
  document.getElementById('updateDialog').showModal()
}
let updatePollInterval = null
let updatePollGeneration = 0

function stopUpdateLogPolling() {
  updatePollGeneration++
  if (updatePollInterval !== null) {
    clearInterval(updatePollInterval)
    updatePollInterval = null
  }
}

const updateLogModal = document.getElementById('updateLogModal')
if (updateLogModal) {
  updateLogModal.addEventListener('close', stopUpdateLogPolling)
}

function parseUpdateRequestIdentity(message) {
  const match = String(message || '').match(
    /\b(v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:\+[0-9A-Za-z.-]+)?) \(request_id=([0-9a-f]{32})\)/
  )
  return match ? { releaseTag: match[1], requestId: match[2] } : null
}

async function performUpdate() {
  const updateDialog = document.getElementById('updateDialog')
  const logModal = document.getElementById('updateLogModal')
  const logContent = document.getElementById('updateLogContent')

  stopUpdateLogPolling()

  // Close the update info dialog and open log modal
  updateDialog.close()
  logModal.showModal()
  logContent.removeAttribute('data-i18n')
  setLocalizedMessage(logContent, 'updates.starting')

  try {
    const response = await apiFetch('/api/version/update', { method: 'POST' })
    const data = await response.json()

    if (response.ok && data.status === 'updating') {
      const requestIdentity = parseUpdateRequestIdentity(data.message)
      if (!requestIdentity) {
        setLocalizedMessage(logContent, 'updates.apiError', {
          error: 'The updater response did not identify the queued request.'
        })
        return
      }
      setTranslatedMessage(logContent, data.message)
      startUpdateLogPolling(requestIdentity)
    } else if (response.ok && data.status === 'simulated') {
      setTranslatedMessage(logContent, data.message || 'Update simulation')
    } else {
      setLocalizedMessage(logContent, 'updates.apiError', {
        error: data.error || data.message || { i18nKey: 'common.unknownError' }
      })
    }
  } catch (error) {
    setLocalizedMessage(logContent, 'updates.requestFailed', { error: error.message })
  }
}

function startUpdateLogPolling(requestIdentity) {
  const logContent = document.getElementById('updateLogContent')
  const successDialog = document.getElementById('updateSuccessDialog')
  const countdownEl = document.getElementById('reloadCountdown')
  const requestHeader = `Update queued for ${requestIdentity.releaseTag} (request_id=${requestIdentity.requestId}).`
  const requestSuccessMarker = `Update completed successfully! (request_id=${requestIdentity.requestId})`
  let pollInFlight = false

  stopUpdateLogPolling()
  const pollGeneration = updatePollGeneration

  updatePollInterval = setInterval(async () => {
    if (pollGeneration !== updatePollGeneration || pollInFlight) return
    pollInFlight = true
    try {
      const res = await apiFetch('/api/version/log')
      if (pollGeneration !== updatePollGeneration) return
      if (res.ok) {
        const data = await res.json()
        if (pollGeneration !== updatePollGeneration) return
        // Every response must still belong to this request. The shared log
        // may have been reset after this poll started or another attempt may
        // have completed while an older request was in flight.
        if (typeof data.log === 'string' && data.log.includes(requestHeader)) {

          // Update log display
          if (logContent.textContent.length !== data.log.length || !logContent.textContent.startsWith(data.log.substring(0, 20))) {
            clearLocalizedMessage(logContent)
            logContent.textContent = data.log
            logContent.scrollTop = logContent.scrollHeight
          }

          // Trigger reload sequence only after the update passes its health check.
          if (data.log.includes(requestSuccessMarker)) {
            if (!successDialog.open) {
              // Stop polling
              stopUpdateLogPolling()

              // Show success dialog
              document.getElementById('updateLogModal').close()
              successDialog.showModal()

              // Start countdown
              let secondsLeft = 15
              countdownEl.textContent = secondsLeft

              const countdownInterval = setInterval(() => {
                secondsLeft--
                countdownEl.textContent = secondsLeft

                if (secondsLeft <= 0) {
                  clearInterval(countdownInterval)
                  window.location.reload()
                }
              }, 1000)
            }
          }
        }
      }
    } catch (e) {
      // Ignore network errors as service might be restarting
      console.log('Poll error (expected during restart):', e)
    } finally {
      pollInFlight = false
    }
  }, 1000)
}
